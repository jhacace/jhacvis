/* Jhacvis.app's real executable. It exists so macOS sees "Jhacvis" (its own bundle, with its own permissions such as
   Location) instead of a bare Python process. It loads the same Python as the virtualenv and runs launcher.py in-process.
   PYLIB, PYBIN, SCRIPT and ROOT are filled in by make_app.sh. */
#include <dlfcn.h>
#include <stdio.h>
#include <unistd.h>

int main(void) {
    void *h = dlopen(PYLIB, RTLD_NOW | RTLD_GLOBAL);
    if (!h) { fprintf(stderr, "Jhacvis: cannot load Python (%s): %s\n", PYLIB, dlerror()); return 1; }
    int (*py_main)(int, char **) = (int (*)(int, char **))dlsym(h, "Py_BytesMain");
    if (!py_main) { fprintf(stderr, "Jhacvis: Py_BytesMain missing\n"); return 1; }
    if (chdir(ROOT) != 0) { perror("Jhacvis: chdir"); return 1; }
    char *args[] = {(char *)PYBIN, (char *)SCRIPT, NULL};   /* argv[0] is the venv python so its site-packages are used */
    return py_main(2, args);
}
