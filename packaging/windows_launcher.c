// The app's executable: runs `-m tvcast` with the Python next to it. A real program rather
// than a shortcut to pythonw.exe, so that Windows shows "TV Cast" in the taskbar, Task Manager
// and the firewall question, and a pinned taskbar button starts the app.
#include <Python.h>
#include <windows.h>

static void check(PyStatus status) {
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR line, int show) {
    wchar_t home[32768];
    DWORD length = GetModuleFileNameW(NULL, home, 32768);
    if (length == 0 || length >= 32768 - 8) return 1;
    wchar_t *slash = wcsrchr(home, L'\\');
    if (!slash) return 1;
    wcscpy(slash + 1, L"python");

    // Isolated: ignores the user's own Python packages and settings
    PyPreConfig before;
    PyPreConfig_InitIsolatedConfig(&before);
    before.utf8_mode = 1;  // file names in any language, whatever the system's code page
    check(Py_PreInitialize(&before));

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;  // compiled when building; the folder may be read-only
    config.install_signal_handlers = 1;
    check(PyConfig_SetString(&config, &config.home, home));
    check(PyConfig_SetString(&config, &config.run_module, L"tvcast"));
    check(PyConfig_SetArgv(&config, __argc, __wargv));
    check(Py_InitializeFromConfig(&config));
    PyConfig_Clear(&config);
    return Py_RunMain();
}
