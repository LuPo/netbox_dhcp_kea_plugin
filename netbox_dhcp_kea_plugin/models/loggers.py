"""Kea's ``loggers`` section, shared by DHCP servers and D2 daemons.

Kea 3.0 and 3.2 write log files only directly in their log directory
(``/var/log/kea``, or ``KEA_LOG_FILE_DIR``) and refuse to start with any other
path. ``kea-dhcp4 -t`` doesn't catch that, so the plugin never takes a path
from an object: the directory is the ``kea_log_dir`` setting and the file is
named after the daemon. Kea rotates the file itself (``maxsize``/``maxver``).
"""

import posixpath

from django.core.validators import MaxValueValidator
from django.db import models

LOG_SEVERITY_FATAL = "FATAL"
LOG_SEVERITY_ERROR = "ERROR"
LOG_SEVERITY_WARN = "WARN"
LOG_SEVERITY_INFO = "INFO"
LOG_SEVERITY_DEBUG = "DEBUG"
LOG_SEVERITY_CHOICES = (
    (LOG_SEVERITY_FATAL, "Fatal"),
    (LOG_SEVERITY_ERROR, "Error"),
    (LOG_SEVERITY_WARN, "Warning"),
    (LOG_SEVERITY_INFO, "Info"),
    (LOG_SEVERITY_DEBUG, "Debug"),
)

# Kea's own range for debuglevel
MAX_LOG_DEBUGLEVEL = 99

# The settings' defaults, also used when a configuration leaves them out
DEFAULT_LOG_DIR = "/var/log/kea"
DEFAULT_LOG_MAXSIZE = 20 * 1024 * 1024
DEFAULT_LOG_MAXVER = 5


def _setting(name, default):
    from netbox.plugins.utils import get_plugin_config

    return get_plugin_config("netbox_dhcp_kea_plugin", name, default)


def log_dir():
    """The directory Kea writes its log files in."""
    return _setting("kea_log_dir", DEFAULT_LOG_DIR)


def log_file_path(logger_name):
    """The log file of the daemon whose root logger is ``logger_name``."""
    return posixpath.join(log_dir(), f"{logger_name}.log")


def log_rotation_problem(maxsize, maxver):
    """Why the kea_log_maxsize and kea_log_maxver settings can't be used, or None."""
    if isinstance(maxsize, bool) or not isinstance(maxsize, int) or maxsize < 1:
        return f"kea_log_maxsize {maxsize!r} must be a positive number of bytes"
    if isinstance(maxver, bool) or not isinstance(maxver, int) or maxver < 1:
        return f"kea_log_maxver {maxver!r} must be a positive number of files"
    return None


class KeaLoggersModel(models.Model):
    """How a Kea daemon logs: to its file under kea_log_dir, to stdout, or both.

    With both outputs off no ``loggers`` key is rendered, and Kea uses its
    defaults.
    """

    log_to_file = models.BooleanField(
        default=True,
        verbose_name="Log to file",
        help_text=(
            "Write the log to a file in Kea's log directory, which Kea rotates itself. "
            "Stork shows the logs it finds in files."
        ),
    )
    log_to_stdout = models.BooleanField(
        default=True,
        verbose_name="Log to stdout",
        help_text="Also write the log to stdout, which systemd keeps in the journal.",
    )
    log_severity = models.CharField(
        max_length=5,
        choices=LOG_SEVERITY_CHOICES,
        default=LOG_SEVERITY_INFO,
        verbose_name="Log severity",
        help_text="The least severe messages logged.",
    )
    log_debuglevel = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(MAX_LOG_DEBUGLEVEL)],
        verbose_name="Log debug level",
        help_text=f"0 to {MAX_LOG_DEBUGLEVEL}, higher is more verbose. Only used with the Debug severity.",
    )

    # The daemon's root logger, which also names its log file. Set by each model.
    KEA_LOGGER_NAME = None

    class Meta:
        abstract = True

    def logging_problems(self):
        """Field → reason for logging values that would mislead. The model's clean() raises them."""
        problems = {}
        if self.log_debuglevel and self.log_severity != LOG_SEVERITY_DEBUG:
            problems["log_debuglevel"] = "A debug level is only used with the Debug severity. Set it to 0."
        return problems

    @property
    def logs_rendered(self):
        """Whether a ``loggers`` section is rendered: at least one output is on."""
        return self.log_to_file or self.log_to_stdout

    @property
    def log_file(self):
        """The file Kea logs to, or None."""
        return log_file_path(self.KEA_LOGGER_NAME) if self.log_to_file else None

    def kea_loggers(self):
        """The ``loggers`` list, or None when neither output is on."""
        outputs = []
        if self.log_to_file:
            outputs.append(
                {
                    "output": self.log_file,
                    "maxsize": _setting("kea_log_maxsize", DEFAULT_LOG_MAXSIZE),
                    "maxver": _setting("kea_log_maxver", DEFAULT_LOG_MAXVER),
                    "flush": True,
                }
            )
        if self.log_to_stdout:
            outputs.append({"output": "stdout"})
        if not outputs:
            return None

        logger = {"name": self.KEA_LOGGER_NAME, "severity": self.log_severity}
        if self.log_severity == LOG_SEVERITY_DEBUG:
            logger["debuglevel"] = self.log_debuglevel
        logger["output-options"] = outputs
        return [logger]
