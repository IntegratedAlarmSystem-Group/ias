#! /usr/bin/env -S python3 -u
"""
Dump alarms from the BSDB core topic in a readable, colorized format.

iasAlarmDumper consumes IasValues from the BSDB core topic, filters for
ALARM-typed values, and prints them to stdout with optional color highlighting
based on alarm state and priority.

Created on Dec 8, 2026
"""

import argparse
import os
import signal
import sys
import uuid
from threading import Event, Lock

from IasLogging.log import Log
from IasBasicTypes.Alarm import Alarm
from IasBasicTypes.AlarmState import AlarmState
from IasBasicTypes.IasType import IASType
from IasBasicTypes.Priority import Priority
from IasKafkaUtils.IaskafkaHelper import IasKafkaHelper
from IasKafkaUtils.KafkaValueConsumer import KafkaValueConsumer, IasValueListener
from IasCdb.CdbReader import CdbReader

# ANSI color codes
RESET = "\033[0m"
BOLD = "\033[1m"
RED = "\033[31m"
YELLOW = "\033[33m"
GREEN = "\033[32m"
ORANGE = "\033[38;5;208m"


def get_priority_color(priority: Priority) -> str:
    """
    Return the ANSI color code for the given alarm priority.

    :param priority: the alarm priority
    :return: the ANSI color code string
    """
    if priority == Priority.CRITICAL:
        return BOLD + RED
    elif priority == Priority.HIGH:
        return RED
    elif priority == Priority.MEDIUM:
        return ORANGE
    else:
        return YELLOW


def get_state_str(state: AlarmState) -> str:
    """
    Return the alarm state as two aligned words: SET/CLEAR and ACK/NACK.

    :param state: the alarm state
    :return: a string like 'SET  NACK', 'CLEAR ACK ' with fixed field widths
    """
    set_clear = "SET  " if state.is_set() else "CLEAR"
    ack = "ACK " if state.is_acked() else "NACK"
    return f"{set_clear} {ack}"


def format_alarm(ias_value, use_color: bool = True, long_format: bool = False,
                 iasios_map: dict = None) -> str:
    """
    Format an IasValue with ALARM type into a readable one-line string.

    The middle column (state + priority in brackets) is padded so that the ID
    always starts at the same column regardless of the state/priority values.

    :param ias_value: the IasValue to format
    :param use_color: if True, apply ANSI color codes
    :param long_format: if True, show full timestamp and fullRunningId;
                        if False, show only the time part and the short id
    :param iasios_map: optional dict mapping IASIO id to IasioDao; if provided
                       and the alarm's short id is found, the tag (or id) from
                       the CDB is displayed instead of the raw short id
    :return: the formatted string
    """
    alarm = Alarm.fromString(ias_value.value)
    frid = ias_value.fullRunningId
    timestamp = ias_value.productionTStampStr or ""
    reliability = "?" if ias_value.iasValidityStr == "UNRELIABLE" else " "

    if long_format:
        ident = frid
        ts = timestamp.ljust(26)
    else:
        ident = ias_value.id
        if iasios_map and ias_value.id in iasios_map:
            ident = iasios_map[ias_value.id].get_tag_to_display()
        if "T" in timestamp:
            ts = timestamp.split("T")[1]
        else:
            ts = timestamp
        # Pad to fixed width for column alignment
        ts = ts.ljust(12)

    ts_with_rel = f"{ts} {reliability}"

    set_clear = "SET  " if alarm.alarmState.is_set() else "CLEAR"
    ack = "ACK " if alarm.alarmState.is_acked() else "NACK"

    if long_format:
        # Long: ACK/NACK SET/CLEAR PRIORITY ID
        prio_str = alarm.priority.name.ljust(8)
        middle = f"{ack} {set_clear} {prio_str}"
        middle_padded = middle.ljust(22)

        if use_color:
            if alarm.alarmState.is_set():
                p_color = get_priority_color(alarm.priority)
                set_clear_part = f"{p_color}{BOLD}{set_clear}{RESET}"
                id_part = f"{p_color}{ident}{RESET}"
            else:
                set_clear_part = set_clear
                id_part = f"{GREEN}{ident}{RESET}"
            ack_part = f"{BOLD}{ack}{RESET}" if not alarm.alarmState.is_acked() else ack
            if alarm.alarmState.is_set():
                prio_part = f"{p_color}{prio_str}{RESET}"
            else:
                prio_part = prio_str
            colored_inner = f"{ack_part} {set_clear_part} {prio_part}"
            padding = " " * (len(middle_padded) - len(middle))
            line = (f"{ts_with_rel} "
                    f"{colored_inner}{padding} "
                    f"{id_part}")
        else:
            line = (f"{ts_with_rel} "
                    f"{middle_padded} "
                    f"{ident}")
    else:
        # Short: ACK/NACK SET/CLEAR ID (no priority name, color suffices)
        middle = f"{ack} {set_clear}"
        middle_padded = middle.ljust(11)

        if use_color:
            if alarm.alarmState.is_set():
                p_color = get_priority_color(alarm.priority)
                set_clear_part = f"{p_color}{BOLD}{set_clear}{RESET}"
                id_part = f"{p_color}{ident}{RESET}"
            else:
                set_clear_part = set_clear
                id_part = f"{GREEN}{ident}{RESET}"
            ack_part = f"{BOLD}{ack}{RESET}" if not alarm.alarmState.is_acked() else ack
            colored_inner = f"{ack_part} {set_clear_part}"
            padding = " " * (len(middle_padded) - len(middle))
            line = (f"{ts_with_rel} "
                    f"{colored_inner}{padding} "
                    f"{id_part}")
        else:
            line = (f"{ts_with_rel} "
                    f"{middle_padded} "
                    f"{ident}")
    return line


def alarm_change_signature(ias_value) -> tuple:
    """
    Return a tuple describing the displayed fields of an alarm, used to
    detect whether an alarm has changed since it was last printed.

    The signature covers: SET/CLEAR state, ACK/NACK, priority, and validity.
    The production timestamp is intentionally excluded so that a re-transmission
    of the same alarm at a later time is not treated as a change.

    :param ias_value: the IasValue with ALARM type
    :return: a tuple (is_set, is_acked, priority_name, validity_str)
    """
    alarm = Alarm.fromString(ias_value.value)
    return (
        alarm.alarmState.is_set(),
        alarm.alarmState.is_acked(),
        alarm.priority.name,
        ias_value.iasValidityStr,
    )


class AlarmDumperListener(IasValueListener):
    """
    Listener that filters ALARM-typed IasValues and prints them.
    """

    def __init__(self, use_color: bool, max_messages: int,
                 filter_set: bool = None,
                 filter_priority: Priority = None,
                 filter_ack: bool = None,
                 long_format: bool = False,
                 iasios_map: dict = None,
                 onchange: bool = False):
        """
        Constructor.

        :param use_color: True to use ANSI color codes in output
        :param max_messages: max number of alarms to print (0 = unlimited)
        :param filter_set: if True, only SET; if False, only CLEAR; if None, no filter
        :param filter_priority: if not None, only print alarms with this priority
        :param filter_ack: if True, only ACKed; if False, only NACKed; if None, no filter
        :param long_format: True to show full timestamp and fullRunningId
        :param iasios_map: optional dict mapping IASIO id to IasioDao for tag display
        :param onchange: if True, print an alarm only when its displayed fields
                         (SET/CLEAR, ACK/NACK, priority, validity) change;
                         the timestamp is not considered a change
        """
        self._use_color = use_color
        self._max_messages = max_messages
        self._filter_set = filter_set
        self._filter_priority = filter_priority
        self._filter_ack = filter_ack
        self._long_format = long_format
        self._iasios_map = iasios_map
        self._onchange = onchange
        self._alarms_processed = 0
        self._last_signatures: dict = {}
        self._mutex = Lock()

    def iasValueReceived(self, ias_value) -> None:
        """
        Process a received IasValue: filter and print if it is an alarm.

        :param ias_value: the received IasValue
        """
        if ias_value.valueType is not IASType.ALARM:
            return

        alarm = Alarm.fromString(ias_value.value)

        if self._filter_set is not None and alarm.alarmState.is_set() != self._filter_set:
            return
        if self._filter_priority is not None and alarm.priority != self._filter_priority:
            return
        if self._filter_ack is not None and alarm.alarmState.is_acked() != self._filter_ack:
            return

        # Bail out if the max was already reached: the poll thread can deliver
        # one more alarm after termination_event is set and before the consumer
        # is closed, and it must not print beyond the requested max.
        if self._max_messages > 0 and self.get_alarms_processed() >= self._max_messages:
            return

        if self._onchange:
            signature = alarm_change_signature(ias_value)
            frid = ias_value.fullRunningId
            with self._mutex:
                if self._last_signatures.get(frid) == signature:
                    return
                self._last_signatures[frid] = signature

        with self._mutex:
            self._alarms_processed += 1
            print(format_alarm(ias_value, self._use_color, self._long_format, self._iasios_map))
            sys.stdout.flush()
            if self._max_messages > 0 and self._alarms_processed >= self._max_messages:
                termination_event.set()

    def get_alarms_processed(self) -> int:
        """
        :return: the number of alarms processed so far
        """
        with self._mutex:
            return self._alarms_processed


# Global termination event (set on CTRL-C or max-messages reached)
termination_event = Event()


def parse_args() -> argparse.Namespace:
    """
    Parse command-line arguments.

    :return: the parsed arguments
    """
    uid = uuid.uuid4().hex[:8]
    parser = argparse.ArgumentParser(
        description='Dump alarms from the BSDB core topic in a readable format')
    parser.add_argument(
        '-k', '--kafkabrokers',
        help='The kafka bootstrap servers to connect to (default to localhost:9092 unless -j/--jCdb is passed or $IAS_CDB env var exists)',
        action='store',
        default=None,
        required=False)
    parser.add_argument(
        '-j', '--jCdb',
        help='The IAS CDB (properties file)',
        action='store',
        default=None,
        required=False)
    parser.add_argument(
        '-c', '--clientid',
        help='Kafka client ID (default iasAlarmDumper-client-<uid>)',
        action='store',
        default=f"iasAlarmDumper-client-{uid}",
        required=False)
    parser.add_argument(
        '-g', '--groupid',
        help='Kafka group ID (default iasAlarmDumper-group-<uid>)',
        action='store',
        default=f"iasAlarmDumper-group-{uid}",
        required=False)
    parser.add_argument(
        '-m', '--max-messages',
        help='The max number of alarms to print (0 = unlimited)',
        action='store',
        type=int,
        default=0,
        required=False)
    parser.add_argument(
        '-t', '--timeout',
        help='The timeout in seconds before exiting (0 = run until CTRL-C)',
        action='store',
        type=float,
        default=0,
        required=False)
    parser.add_argument(
        '-C', '--color',
        help='Color output: on, off, or auto (default: auto)',
        action='store',
        choices=['on', 'off', 'auto'],
        default='auto',
        required=False)
    parser.add_argument(
        '-s', '--state',
        help='Filter by alarm state: SET or CLEAR',
        action='store',
        choices=['SET', 'CLEAR'],
        default=None,
        required=False)
    parser.add_argument(
        '-p', '--priority',
        help='Filter by alarm priority',
        action='store',
        choices=['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'],
        default=None,
        required=False)
    parser.add_argument(
        '-a', '--ack',
        help='Filter by acknowledgment: ack (only ACKed) or nack (only NOT ACKed)',
        action='store',
        choices=['ack', 'nack'],
        default=None,
        required=False)
    parser.add_argument(
        '-l', '--long',
        help='Long format: show full timestamp and fullRunningId (default: short format with time-only and short id)',
        action='store_true',
        default=False,
        required=False)
    parser.add_argument(
        '-o', '--onchange',
        help='Print an alarm only when one of its displayed fields changes '
             '(SET/CLEAR, ACK/NACK, priority, validity). The timestamp is not '
             'considered a change. (default: print every alarm received)',
        action='store_true',
        default=False,
        required=False)
    parser.add_argument(
        '-lf', '--logLevelFile',
        help='Logging level for the file logger (default: info)',
        action='store',
        choices=['info', 'debug', 'warning', 'error', 'critical'],
        default='info',
        required=False)
    parser.add_argument(
        '-lc', '--logLevelConsole',
        help='Logging level for the console logger (default: error)',
        action='store',
        choices=['info', 'debug', 'warning', 'error', 'critical'],
        default='error',
        required=False)
    return parser.parse_args()


def resolve_color(color_option: str) -> bool:
    """
    Resolve the --color option to a boolean.

    :param color_option: the value of --color ('on', 'off', or 'auto')
    :return: True if colors should be used
    """
    if color_option == 'on':
        return True
    elif color_option == 'off':
        return False
    else:  # auto
        if os.environ.get('NO_COLOR') is not None:
            return False
        if not sys.stdout.isatty():
            return False
        term = os.environ.get('TERM', '')
        return term not in ('', 'dumb')


def main() -> int:
    """
    Main entry point for iasAlarmDumper.

    :return: 0 on success
    """
    global termination_event
    termination_event = Event()

    args = parse_args()
    Log.init_log_from_cmdline_args(args, __file__)

    use_color = resolve_color(args.color)

    filter_set = None if args.state is None else (args.state == 'SET')
    filter_priority = Priority.value_of(args.priority) if args.priority else None
    filter_ack = None if args.ack is None else (args.ack == 'ack')

    # Load IASIO definitions from the CDB to display tags instead of raw short ids.
    # Only needed in short format: long format prints the full running id (frid)
    # directly, so the IASIO tag lookup is not used.
    iasios_map = None
    if args.jCdb and not args.long:
        reader = CdbReader(args.jCdb)
        iasios_map = {iasio.id: iasio for iasio in reader.get_iasios()}

    listener = AlarmDumperListener(
        use_color=use_color,
        max_messages=args.max_messages,
        filter_set=filter_set,
        filter_priority=filter_priority,
        filter_ack=filter_ack,
        long_format=args.long,
        iasios_map=iasios_map,
        onchange=args.onchange)

    bsdb_url = IasKafkaHelper.get_bsdb_url(args.kafkabrokers, args.jCdb)

    consumer = KafkaValueConsumer(
        listener=listener,
        kafkabrokers=bsdb_url,
        clientid=args.clientid,
        groupid=args.groupid)

    def interrupt_handler(signum, frame):
        """Handle CTRL-C for clean shutdown."""
        print()
        termination_event.set()

    signal.signal(signal.SIGINT, interrupt_handler)

    consumer.start()

    if args.timeout > 0:
        termination_event.wait(timeout=args.timeout)
    else:
        termination_event.wait()

    consumer.close()

    print(f"{listener.get_alarms_processed()} alarms processed")
    return 0


if __name__ == '__main__':
    try:
        exit(main())
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        exit(1)
