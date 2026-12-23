package org.eso.ias.logging;

import ch.qos.logback.core.status.OnPrintStreamStatusListenerBase;
import ch.qos.logback.core.status.Status;

/**
 * A logback status listener that reports only the important status messages.
 *
 * Logback collects "status" messages while it configures itself (the
 * "This is logback-classic version ...", "Trying to configure with ...",
 * "Found resource ..." lines). By default, or when a printing listener is
 * registered, all of them are shown on the console, which is very noisy at
 * the startup of every IAS tool.
 *
 * This listener prints only the status messages at WARN and ERROR level:
 * the normal startup chatter (INFO) is suppressed, while a real
 * configuration problem (a failing appender, an unreadable file, a
 * malformed configuration, ...) is still reported on the console (stderr).
 *
 * It is registered by iasRun through the
 * {@code logback.statusListenerClass} Java property (see
 * {@code iasRun.py::setProps()}); it can also be referenced directly from a
 * logback configuration file as:
 * <pre>
 *   &lt;statusListener class="org.eso.ias.logging.ErrorStatusListener"/&gt;
 * </pre>
 *
 * @author acaproni
 */
public class ErrorStatusListener extends OnPrintStreamStatusListenerBase {

    /**
     * The status messages are printed on stdout, so as to be visible next to
     * the rest of the startup output (stderr is not captured by some
     * environments).
     *
     * @return the PrintStream on which the status messages are printed
     */
    @Override
    protected java.io.PrintStream getPrintStream() {
        return System.out;
    }

    /**
     * Print the status message only if it is at least at WARN level.
     *
     * @param status the status message received from logback
     */
    @Override
    public void addStatusEvent(Status status) {
        if (status.getLevel() >= Status.WARN) {
            super.addStatusEvent(status);
        }
    }
}
