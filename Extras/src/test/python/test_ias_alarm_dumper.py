"""
Unit tests for iasAlarmDumper.

Tests the formatting logic, filtering, and listener behavior without
requiring a real Kafka broker.
"""
import os
import sys
from unittest.mock import patch, MagicMock

import pytest

# Add the main python source dir so we can import iasAlarmDumper as a module
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "main", "python"))

from IasBasicTypes.Alarm import Alarm
from IasBasicTypes.AlarmState import AlarmState
from IasBasicTypes.Priority import Priority
from IasBasicTypes.IasType import IASType


ALARM_JSON = (
    '{"value":"SET_UNACK:CRITICAL",'
    '"readFromBsdbTStamp":"2026-12-08T10:00:00.0",'
    '"productionTStamp":"2026-12-08T09:59:59.0",'
    '"mode":"OPERATIONAL","iasValidity":"RELIABLE",'
    '"fullRunningId":"(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)",'
    '"valueType":"ALARM"}'
)

CLEAR_ALARM_JSON = (
    '{"value":"CLEAR_ACK:LOW",'
    '"readFromBsdbTStamp":"2026-12-08T10:00:00.0",'
    '"productionTStamp":"2026-12-08T09:59:59.0",'
    '"mode":"OPERATIONAL","iasValidity":"RELIABLE",'
    '"fullRunningId":"(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)",'
    '"valueType":"ALARM"}'
)

NON_ALARM_JSON = (
    '{"value":"42",'
    '"readFromBsdbTStamp":"2026-12-08T10:00:00.0",'
    '"productionTStamp":"2026-12-08T09:59:59.0",'
    '"mode":"OPERATIONAL","iasValidity":"RELIABLE",'
    '"fullRunningId":"(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)",'
    '"valueType":"LONG"}'
)


def _make_ias_value(json_str: str):
    """Build an IasValue from a JSON string."""
    from IasBasicTypes.IasValue import IasValue
    return IasValue.fromJSon(json_str)


class TestGetPriorityColor:

    def test_critical_is_bold_red(self):
        from iasAlarmDumper import get_priority_color, BOLD, RED
        assert get_priority_color(Priority.CRITICAL) == BOLD + RED

    def test_high_is_red(self):
        from iasAlarmDumper import get_priority_color, RED
        assert get_priority_color(Priority.HIGH) == RED

    def test_medium_is_orange(self):
        from iasAlarmDumper import get_priority_color, ORANGE
        assert get_priority_color(Priority.MEDIUM) == ORANGE

    def test_low_is_yellow(self):
        from iasAlarmDumper import get_priority_color, YELLOW
        assert get_priority_color(Priority.LOW) == YELLOW


class TestGetStateStr:

    def test_set_unack(self):
        from iasAlarmDumper import get_state_str
        assert get_state_str(AlarmState.SET_UNACK) == "SET   NACK"

    def test_set_ack(self):
        from iasAlarmDumper import get_state_str
        assert get_state_str(AlarmState.SET_ACK) == "SET   ACK "

    def test_clear_unack(self):
        from iasAlarmDumper import get_state_str
        assert get_state_str(AlarmState.CLEAR_UNACK) == "CLEAR NACK"

    def test_clear_ack(self):
        from iasAlarmDumper import get_state_str
        assert get_state_str(AlarmState.CLEAR_ACK) == "CLEAR ACK "


class TestFormatAlarm:

    def test_format_with_color(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=True, long_format=True)
        assert "(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)" in result
        assert "SET" in result
        assert "NACK" in result
        assert "CRITICAL" in result
        assert "\033[" in result
        # SET should be bold
        assert "\033[1mSET" in result
        # NACK should be bold
        assert "\033[1mNACK" in result
        # CRITICAL should be bold red
        assert "\033[1m" in result

    def test_format_without_color(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=True)
        assert "(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)" in result
        assert "NACK SET" in result
        assert "CRITICAL" in result
        assert "\033[" not in result

    def test_format_contains_full_timestamp_when_long(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=True)
        assert "2026-12-08T09:59:59.0" in result

    def test_format_short_uses_time_only(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=False)
        assert "09:59:59.0" in result
        assert "2026-12-08" not in result

    def test_format_short_uses_id_not_frid(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=False)
        assert " V" in result
        assert "(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)" not in result

    def test_format_long_uses_frid(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=True)
        assert "(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)" in result

    def test_alignment_ids_start_at_same_column(self):
        from iasAlarmDumper import format_alarm
        ias_value_set = _make_ias_value(ALARM_JSON)
        ias_value_clear = _make_ias_value(CLEAR_ALARM_JSON)
        line_set = format_alarm(ias_value_set, use_color=False, long_format=False)
        line_clear = format_alarm(ias_value_clear, use_color=False, long_format=False)
        id_col_set = line_set.rindex(" V")
        id_col_clear = line_clear.rindex(" V")
        assert id_col_set == id_col_clear

    def test_long_colored_alignment_across_priorities(self):
        from iasAlarmDumper import format_alarm
        # Build alarm values with different priorities (LOW=3 chars, CRITICAL=8 chars)
        low_json = (
            '{"value":"SET_UNACK:LOW",'
            '"readFromBsdbTStamp":"2026-12-08T10:00:00.0",'
            '"productionTStamp":"2026-12-08T09:59:59.0",'
            '"mode":"OPERATIONAL","iasValidity":"RELIABLE",'
            '"fullRunningId":"(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)",'
            '"valueType":"ALARM"}'
        )
        crit_json = (
            '{"value":"SET_UNACK:CRITICAL",'
            '"readFromBsdbTStamp":"2026-12-08T10:00:00.0",'
            '"productionTStamp":"2026-12-08T09:59:59.0",'
            '"mode":"OPERATIONAL","iasValidity":"RELIABLE",'
            '"fullRunningId":"(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)",'
            '"valueType":"ALARM"}'
        )
        line_low = format_alarm(_make_ias_value(low_json), use_color=True, long_format=True)
        line_crit = format_alarm(_make_ias_value(crit_json), use_color=True, long_format=True)
        # Strip ANSI codes to compare the actual column position of the ID
        import re
        ansi = re.compile(r"\033\[[0-9;]*m")
        plain_low = ansi.sub("", line_low)
        plain_crit = ansi.sub("", line_crit)
        assert plain_low.index("(Sys:S)") == plain_crit.index("(Sys:S)")

    def test_reliable_shows_space(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=False)
        # After the timestamp: space + space (reliability char is space)
        assert "09:59:59.0  " in result

    def test_unreliable_shows_question_mark(self):
        from iasAlarmDumper import format_alarm
        unreliable_json = (
            '{"value":"SET_UNACK:CRITICAL",'
            '"readFromBsdbTStamp":"2026-12-08T10:00:00.0",'
            '"productionTStamp":"2026-12-08T09:59:59.0",'
            '"mode":"OPERATIONAL","iasValidity":"UNRELIABLE",'
            '"fullRunningId":"(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)",'
            '"valueType":"ALARM"}'
        )
        ias_value = _make_ias_value(unreliable_json)
        result = format_alarm(ias_value, use_color=False, long_format=False)
        assert "09:59:59.0   ?" in result


class TestAlarmDumperListener:

    def test_ignores_non_alarm_values(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        listener = AlarmDumperListener(use_color=False, max_messages=0)
        ias_value = _make_ias_value(NON_ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 0
        captured = capsys.readouterr()
        assert captured.out == ""

    def test_prints_alarm_value(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        listener = AlarmDumperListener(use_color=False, max_messages=0)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 1
        captured = capsys.readouterr()
        assert "NACK SET" in captured.out

    def test_filter_by_state(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        # ALARM_JSON is SET, filter CLEAR should not match
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_set=False)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 0

    def test_filter_by_state_match(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        # ALARM_JSON is SET, filter SET should match
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_set=True)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 1

    def test_filter_by_priority(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_priority=Priority.LOW)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 0

    def test_filter_by_priority_match(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_priority=Priority.CRITICAL)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 1

    def test_filter_by_ack_nack(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        # ALARM_JSON is SET_UNACK, so filter_ack=False (nack) should match
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_ack=False)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 1

    def test_filter_by_ack_ack_excludes_nack(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        # ALARM_JSON is SET_UNACK, so filter_ack=True (ack) should NOT match
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_ack=True)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 0

    def test_filter_ack_and_priority_and(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        # ALARM_JSON is SET_UNACK CRITICAL: nack+critical should match
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_ack=False,
            filter_priority=Priority.CRITICAL)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 1

    def test_filter_ack_and_priority_no_match(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        # ALARM_JSON is SET_UNACK CRITICAL: ack+critical should NOT match
        listener = AlarmDumperListener(
            use_color=False, max_messages=0, filter_ack=True,
            filter_priority=Priority.CRITICAL)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert listener.get_alarms_processed() == 0

    def test_max_messages_triggers_termination(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        from iasAlarmDumper import termination_event
        termination_event.clear()
        listener = AlarmDumperListener(use_color=False, max_messages=1)
        ias_value = _make_ias_value(ALARM_JSON)
        listener.iasValueReceived(ias_value)
        assert termination_event.is_set()
        termination_event.clear()


class TestFormatAlarmWithIasiosMap:

    def test_short_format_shows_tag_from_cdb(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        iasios_map = {"V": MagicMock(get_tag_to_display=MagicMock(return_value="MyTag"))}
        result = format_alarm(ias_value, use_color=False, long_format=False, iasios_map=iasios_map)
        assert "MyTag" in result
        assert " V" not in result.split("MyTag")[0]  # raw id not shown

    def test_short_format_falls_back_to_id_when_not_in_map(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        iasios_map = {"OTHER": MagicMock(get_tag_to_display=MagicMock(return_value="OtherTag"))}
        result = format_alarm(ias_value, use_color=False, long_format=False, iasios_map=iasios_map)
        assert " V" in result

    def test_short_format_no_map_shows_raw_id(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        result = format_alarm(ias_value, use_color=False, long_format=False, iasios_map=None)
        assert " V" in result

    def test_long_format_ignores_iasios_map(self):
        from iasAlarmDumper import format_alarm
        ias_value = _make_ias_value(ALARM_JSON)
        iasios_map = {"V": MagicMock(get_tag_to_display=MagicMock(return_value="MyTag"))}
        result = format_alarm(ias_value, use_color=False, long_format=True, iasios_map=iasios_map)
        # Long format always shows full frid, not the tag
        assert "(Sys:S)@(Pl:P)@(C:C)@(V:IASIO)" in result

    def test_listener_passes_iasios_map(self, capsys):
        from iasAlarmDumper import AlarmDumperListener
        ias_value = _make_ias_value(ALARM_JSON)
        iasios_map = {"V": MagicMock(get_tag_to_display=MagicMock(return_value="TaggedAlarm"))}
        listener = AlarmDumperListener(use_color=False, max_messages=0, iasios_map=iasios_map)
        listener.iasValueReceived(ias_value)
        captured = capsys.readouterr()
        assert "TaggedAlarm" in captured.out


class TestResolveColor:

    def test_on_returns_true(self):
        from iasAlarmDumper import resolve_color
        assert resolve_color('on') is True

    def test_off_returns_false(self):
        from iasAlarmDumper import resolve_color
        assert resolve_color('off') is False

    def test_auto_returns_true_if_tty(self):
        from iasAlarmDumper import resolve_color
        with patch('sys.stdout') as mock_stdout, patch('os.environ', {'TERM': 'xterm-256color'}):
            mock_stdout.isatty.return_value = True
            assert resolve_color('auto') is True

    def test_auto_returns_false_if_not_tty(self):
        from iasAlarmDumper import resolve_color
        with patch('sys.stdout') as mock_stdout, patch('os.environ', {'TERM': 'xterm-256color'}):
            mock_stdout.isatty.return_value = False
            assert resolve_color('auto') is False

    def test_auto_returns_false_if_no_color(self):
        from iasAlarmDumper import resolve_color
        with patch('sys.stdout') as mock_stdout, patch('os.environ', {'TERM': 'xterm-256color', 'NO_COLOR': ''}):
            mock_stdout.isatty.return_value = True
            assert resolve_color('auto') is False

    def test_auto_returns_false_if_term_dumb(self):
        from iasAlarmDumper import resolve_color
        with patch('sys.stdout') as mock_stdout, patch('os.environ', {'TERM': 'dumb'}):
            mock_stdout.isatty.return_value = True
            assert resolve_color('auto') is False

    def test_auto_returns_false_if_term_empty(self):
        from iasAlarmDumper import resolve_color
        with patch('sys.stdout') as mock_stdout, patch('os.environ', {}):
            mock_stdout.isatty.return_value = True
            assert resolve_color('auto') is False
