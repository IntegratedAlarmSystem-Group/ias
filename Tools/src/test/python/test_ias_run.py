#! /usr/bin/env python3
'''
Created on Dec 23, 2026

Tests of the command line handling of iasRun, in particular the
handling of ``-h``/``--help`` (forwarded to the java/scala program)
and ``-H``/``--helpIasRun`` (the help of iasRun itself).

@author: acaproni
'''
import importlib.util
import io
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

from IasLogging.log import Log


def _ias_run_path():
    '''
    Absolute path of the iasRun.py under test (the one in src/main/python).

    iasRun.py is NOT importable: the gradle build copies the top-level
    *.py files of src/main/python to build/bin (stripping the .py
    extension, as executables), while only the *subdirectories* become
    site-packages modules (CopyPyMods, see IasBuild.kt). The test PYTHONPATH
    therefore contains the packages (IasLogging, IasTools, ...) but not
    iasRun itself, so it must be loaded from its file path.

    @return the absolute path of iasRun.py
    '''
    return str(Path(__file__).resolve().parent.parent.parent / "main" / "python" / "iasRun.py")


def _load_ias_run():
    '''
    Load iasRun.py as a module from its file path.

    iasRun.py is a script (not a package module), so it is loaded
    explicitly from the path (see _ias_run_path()).

    @return the loaded module
    '''
    spec = importlib.util.spec_from_file_location("ias_run", _ias_run_path())
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _StderrCaptureHandler(logging.Handler):
    '''
    Logging handler that writes to a memory buffer.

    IAS logging is initialized once per process (Log.init_logging ignores
    repeated calls) and its console handler is attached to the stderr of
    the moment of the initialization, which pytest's capsys cannot
    capture. This handler is attached to the root logger for the duration
    of a test, so that log messages are also captured in ``captured``.
    '''

    def __init__(self):
        super().__init__()
        self.captured = io.StringIO()
        self.setFormatter(logging.Formatter('%(levelname)s %(message)s'))

    def emit(self, record):
        self.captured.write(self.format(record) + "\n")


class TestIasRunCmdline():
    """
    Tests of the iasRun command line handling.

    These tests call ``iasRun.main()`` with different ``sys.argv``
    values and check the return code and the printed output.
    """

    @classmethod
    def setup_class(cls):
        Log.init_logging(__file__)
        cls.LOGGER = logging.getLogger(__class__.__name__)
        cls.LOGGER.info("Starting TestIasRunCmdline tests")
        cls.ias_run = _load_ias_run()

    def setup_method(self):
        # Isolate the IAS folders used by iasRun (check_ias_folders) in a
        # fresh directory under the system temp area ($TMPDIR, else /tmp —
        # accessible on all environments, Jenkins included). A hardcoded
        # path is not usable (e.g. /tmp/test does not exist on the
        # Jenkins agent).
        #
        # Deliberate deviation from the IAS test convention "delete on
        # success, keep on failure": the content of these folders is not
        # needed for investigation (iasRun only tests their writability,
        # and the JVM launch is faked), so the folder is always removed.
        self.temp_base = Path(tempfile.mkdtemp(prefix="iasrun_test_"))
        self.env_backup = {}
        for var in ("IAS_LOGS_FOLDER", "IAS_TMP_FOLDER", "IAS_CONFIG_FOLDER"):
            self.env_backup[var] = os.environ.get(var)
            sub = str(self.temp_base / var.lower())
            os.environ[var] = sub
            os.makedirs(sub, exist_ok=True)
        self._orig_argv = sys.argv
        # Capture log messages emitted during the test (see
        # _StderrCaptureHandler for the reason)
        self._log_handler = _StderrCaptureHandler()
        logging.getLogger().addHandler(self._log_handler)

    def teardown_method(self):
        '''Restore the environment and remove the temp IAS folders.

        The folders are removed whether the test passed or failed (see the
        comment in setup_method): their content is not useful for
        investigation.
        '''
        sys.argv = self._orig_argv
        logging.getLogger().removeHandler(self._log_handler)
        for var, old in self.env_backup.items():
            if old is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = old
        shutil.rmtree(self.temp_base, ignore_errors=True)

    def _output(self, capsys):
        '''
        All the output produced by main(): stdout+stderr captured by pytest
        plus the log messages captured by the test handler.

        @param capsys: the pytest capsys fixture
        @return the combined output string
        '''
        captured = capsys.readouterr()
        return captured.out + captured.err + self._log_handler.captured.getvalue()

    def _run_main(self, argv):
        '''
        Call iasRun.main() with the given argv.

        @param argv: the command line arguments (without the program name)
        @return the return code of main()
        '''
        sys.argv = ["iasRun"] + argv
        return self.ias_run.main()

    def test_help_switch_prints_iasrun_help_and_exits_0(self, capsys):
        '''-H alone: iasRun help is printed and the exit code is 0.'''
        ret = self._run_main(["-H"])
        out = self._output(capsys)
        assert ret == 0
        assert "--helpIasRun" in out
        assert "--logfileId" in out
        assert "forwarded to the java/scala program" in out

    def test_help_switch_with_class_name_still_prints_help_and_exits_0(self, capsys):
        '''-H with -r (and other args): -r is ignored, help is printed, exit 0.'''
        ret = self._run_main(["-H", "-r", "org.eso.ias.supervisor.Supervisor", "-i", "ID1"])
        out = self._output(capsys)
        assert ret == 0
        assert "--helpIasRun" in out
        # The class must not have been run: no "Start IASRun" log message
        assert "Start IASRun" not in out

    def test_help_switch_wins_over_other_args(self, capsys):
        '''-H wins over other args: help is printed, exit 0.'''
        ret = self._run_main(["-i", "ID1", "-r", "com.example.Foo", "-h", "-H"])
        out = self._output(capsys)
        assert ret == 0
        assert "--helpIasRun" in out
        assert "cannot be the value of -i" not in out

    def test_help_switch_wins_over_invalid_i_wrapper_order(self, capsys):
        '''-H wins even over ``-i -H`` (the case produced by ``iasSupervisor -H``):
        it is detected on the raw command line, before argparse rejects the
        missing -i value. Help is printed, exit 0.'''
        ret = self._run_main(["-i", "-H", "-r", "com.example.Foo", "-H"])
        out = self._output(capsys)
        assert ret == 0
        assert "--helpIasRun" in out
        assert "cannot be the value of -i" not in out
        assert "expected one argument" not in out

    def test_missing_class_name_is_an_error(self, capsys):
        '''Without -r (and without -H) main() exits with an error.'''
        sys.argv = ["iasRun"]
        try:
            ret = self.ias_run.main()
        except SystemExit as e:
            ret = e.code
        out = self._output(capsys)
        assert ret != 0
        assert "missing class name" in out

    def test_i_followed_by_option_is_a_clear_error(self, capsys):
        '''The case produced by `iasSupervisor -h`: `-i -h -r ... -h`.

        argparse would raise "expected one argument"; iasRun re-emits a
        clearer message and does not run the JVM.
        '''
        ret = self._run_main(["-i", "-h", "-r", "com.example.Foo", "-h"])
        out = self._output(capsys)
        assert ret != 0
        assert "expected one argument" in out
        assert "cannot be the value of -i" in out

    def test_i_with_equals_option_value_is_a_clear_error(self, capsys):
        '''``-i=-h`` (the value starts with -) is rejected with a clear error.'''
        ret = self._run_main(["-i=-h", "-r", "com.example.Foo"])
        out = self._output(capsys)
        assert ret != 0
        assert "must not be an option" in out

    def test_h_is_forwarded_to_the_jvm(self, capsys, monkeypatch):
        '''-h is not consumed by iasRun: with -r it is forwarded to the JVM.

        The real ``subprocess.run`` and the IAS folders check are replaced
        by fakes, so the test does not depend on an installed IAS
        environment (e.g. it works in CI, where the IAS folders are not
        set): what is checked is that iasRun invokes ``java`` with the
        class name and ``-h``.
        '''
        recorded = {}

        class FakeCompleted:
            returncode = 0

        def fake_run(cmd, *args, **kwargs):
            recorded["cmd"] = cmd
            return FakeCompleted()

        monkeypatch.setattr(self.ias_run, "run", fake_run)
        monkeypatch.setattr(self.ias_run.DefaultPaths, "check_ias_folders",
                            lambda: True)
        ret = self._run_main(["-h", "-i", "MYSUP", "-r", "com.example.DoesNotExist"])
        out = self._output(capsys)
        # iasRun must NOT have treated -h as its own error...
        assert "cannot be the value of -i" not in out
        assert "expected one argument" not in out
        # ...and the JVM must have been invoked with the class name and -h
        cmd = recorded["cmd"]
        assert cmd[0] == "java"
        assert "com.example.DoesNotExist" in cmd
        assert "-h" in cmd[cmd.index("com.example.DoesNotExist") + 1:]

    def test_help_long_is_forwarded_to_the_jvm(self, capsys, monkeypatch):
        '''--help (and -h) are not consumed by iasRun: with -r they are both
        forwarded to the JVM.

        This guards against argparse prefix matching: with the default
        allow_abbrev=True, ``--help`` would be accepted as an unambiguous
        prefix of ``--helpIasRun``, set helpIasRun=True and be dropped from
        the forwarded arguments — while iasRun reads the help flag only on
        the raw command line, so the request would be lost and the JVM
        tool would start a normal run instead of printing its help.
        The parser must therefore be constructed with allow_abbrev=False.

        The real ``subprocess.run`` and the IAS folders check are replaced
        by fakes (environment independence, see test_h_is_forwarded_to_the_jvm):
        what is checked is that iasRun invokes ``java`` with the class name,
        the tool argument, and ``--help``/``-h``.
        '''
        recorded = {}

        class FakeCompleted:
            returncode = 0

        def fake_run(cmd, *args, **kwargs):
            recorded["cmd"] = cmd
            return FakeCompleted()

        monkeypatch.setattr(self.ias_run, "run", fake_run)
        monkeypatch.setattr(self.ias_run.DefaultPaths, "check_ias_folders",
                            lambda: True)
        # --help after the tool argument (the case that broke with
        # allow_abbrev=True), -h alongside: both must reach the JVM
        self._run_main(["-r", "org.eso.ias.supervisor.Supervisor", "SUP",
                        "--help", "-h"])
        cmd = recorded["cmd"]
        i = cmd.index("org.eso.ias.supervisor.Supervisor")
        forwarded = cmd[i + 1:]
        # iasRun must NOT have consumed either flag
        assert "--help" in forwarded
        assert "-h" in forwarded
        # ...and the tool argument must have survived in between
        assert "SUP" in forwarded

    def test_ias_run_missing_i_value_helper(self):
        '''Unit test of the ias_run_missing_i_value() detection helper.'''
        f = self.ias_run.ias_run_missing_i_value
        assert f(["iasRun", "-i", "-h", "-r", "X", "-h"]) is True
        assert f(["iasRun", "-r", "X", "-i"]) is True
        assert f(["iasRun", "-i", "ID", "-r", "X"]) is False
        assert f(["iasRun", "-h", "-i", "ID", "-r", "X"]) is False
        assert f(["iasRun", "-r", "X"]) is False
