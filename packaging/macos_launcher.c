// The app's executable: runs `-m tvcast` with the Python inside the bundle. A real program
// rather than a script, so that macOS shows "TV Cast" and gives permissions to the app.
#include <Python.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>

static void check(PyStatus status) {
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
}

int main(int argc, char **argv) {
    char raw[PATH_MAX], program[PATH_MAX], home[PATH_MAX + 32];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) || !realpath(raw, program)) return 1;
    snprintf(home, sizeof home, "%s/../Resources/python", dirname(program));

    // Isolated: ignores the user's own Python packages and settings
    PyPreConfig before;
    PyPreConfig_InitIsolatedConfig(&before);
    before.utf8_mode = 1;  // apps started from Finder have no language settings
    check(Py_PreInitialize(&before));

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;          // would break the app's signature
    config.install_signal_handlers = 1; // also ignores SIGPIPE, when the TV hangs up
    check(PyConfig_SetBytesString(&config, &config.home, home));
    check(PyConfig_SetBytesString(&config, &config.run_module, "tvcast"));
    check(PyConfig_SetBytesArgv(&config, argc, argv));
    check(Py_InitializeFromConfig(&config));
    PyConfig_Clear(&config);
    return Py_RunMain();
}
