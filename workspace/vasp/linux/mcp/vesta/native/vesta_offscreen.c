/* Keep VESTA-gui's OpenGL window off-screen and write one PNG.
 *
 * libVESTA's -o png path creates an empty file. The pixels exist only after
 * the GUI has a GL context. This library lets command-line mode continue into
 * that GUI, hides the window, then reads the framebuffer.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <png.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef unsigned int GLenum;
typedef int GLint;
typedef int GLsizei;
typedef unsigned char GLubyte;
typedef void GLvoid;

enum {
    GL_PACK_ALIGNMENT = 0x0D05,
    GL_UNPACK_ALIGNMENT = 0x0CF5,
    GL_VIEWPORT = 0x0BA2,
    GL_RGB = 0x1907,
    GL_UNSIGNED_BYTE = 0x1401,
    GL_BACK = 0x0405
};

typedef struct _XDisplay Display;
typedef unsigned long GLXDrawable;

static int (*real_parse)(char **, int);
static void (*real_swap)(Display *, GLXDrawable);
static void (*real_show)(void *);
static void (*real_show_all)(void *);
static void (*real_present)(void *);

static int armed;
static volatile int saved;
static int good_swaps;
static int pump_id;
static void *toplevel;
static char output_path[4096];

static void *watchdog(void *arg) {
    (void)arg;
    sleep(8);
    if (!saved) {
        fprintf(stderr, "vesta_offscreen: no frame\n");
        _exit(2);
    }
    return NULL;
}

static void start_watchdog(void) {
    static int started;
    pthread_t thread;
    if (started) {
        return;
    }
    started = 1;
    if (pthread_create(&thread, NULL, watchdog, NULL) == 0) {
        pthread_detach(thread);
    }
}

static void start_pump(void *widget);

static int hide_enabled(void) {
    const char *flag = getenv("VESTA_OFFSCREEN_HIDE");
    return flag == NULL || strcmp(flag, "0") != 0;
}

static void *sym(const char *name) {
    return dlsym(RTLD_DEFAULT, name);
}

/* Requested framebuffer resolution; render at this size, never upscale pixels. */
static int target_dimension(const char *name, int fallback) {
    const char *value = getenv(name);
    int size = value ? atoi(value) : fallback;
    return size >= 256 && size <= 3800 ? size : fallback;
}

static void hide_window(void *widget) {
    int (*is_toplevel)(void *) = sym("gtk_widget_is_toplevel");
    void (*resize)(void *, int, int) = sym("gtk_window_resize");
    void (*move)(void *, int, int) = sym("gtk_window_move");
    void (*opacity)(void *, double) = sym("gtk_widget_set_opacity");
    void (*skip_taskbar)(void *, int) = sym("gtk_window_set_skip_taskbar_hint");
    void (*skip_pager)(void *, int) = sym("gtk_window_set_skip_pager_hint");
    void (*decorated)(void *, int) = sym("gtk_window_set_decorated");
    if (is_toplevel == NULL || !is_toplevel(widget)) {
        return;
    }
    start_pump(widget);
    if (resize != NULL) {
        resize(widget, target_dimension("VESTA_OFFSCREEN_WIDTH", 3200) + 314,
               target_dimension("VESTA_OFFSCREEN_HEIGHT", 2400) + 277);
    }
    if (decorated != NULL) {
        decorated(widget, 0);
    }
    if (skip_taskbar != NULL) {
        skip_taskbar(widget, 1);
    }
    if (skip_pager != NULL) {
        skip_pager(widget, 1);
    }
    if (move != NULL) {
        move(widget, -4000, -4000);
    }
    if (opacity != NULL) {
        opacity(widget, 0.0);
    }
}

static void redraw_child(void *widget, void *data) {
    void (*queue)(void *) = sym("gtk_widget_queue_draw");
    unsigned long (*container_type)(void) = sym("gtk_container_get_type");
    int (*is_a)(void *, unsigned long) = sym("g_type_check_instance_is_a");
    void (*foreach)(void *, void (*)(void *, void *), void *) = sym("gtk_container_forall");
    (void)data;
    if (queue) queue(widget);
    if (foreach && container_type && is_a && is_a(widget, container_type()))
        foreach(widget, redraw_child, NULL);
}

static void capture(void);

static int pump_draw(void *data) {
    void (*queue)(void *) = sym("gtk_widget_queue_draw");
    static int ticks;
    void (*resize)(void *, int, int) = sym("gtk_window_resize");
    (void)data;
    if (resize && toplevel && ticks++ < 8) resize(toplevel, target_dimension("VESTA_OFFSCREEN_WIDTH", 3200) + 314,
        target_dimension("VESTA_OFFSCREEN_HEIGHT", 2400) + 277);
    if (saved || toplevel == NULL) {
        return 0;
    }
    if (queue != NULL) {
        redraw_child(toplevel, NULL);
    }
    if (ticks >= 12) capture();
    return 1;
}

static void start_pump(void *widget) {
    int (*is_toplevel)(void *) = sym("gtk_widget_is_toplevel");
    if (!is_toplevel || !is_toplevel(widget)) return;
    unsigned int (*timeout_add)(unsigned int, int (*)(void *), void *) = sym("g_timeout_add");
    if (toplevel == NULL) {
        toplevel = widget;
    }
    if (pump_id == 0 && timeout_add != NULL) {
        pump_id = (int)timeout_add(100, pump_draw, NULL);
    }
    start_watchdog();
}

static int write_png(const char *path, const unsigned char *rgb, int width, int height) {
    FILE *fp = fopen(path, "wb");
    png_structp png = NULL;
    png_infop info = NULL;
    png_bytep *rows = NULL;
    int y;
    int ok = 0;
    if (fp == NULL) {
        return 0;
    }
    png = png_create_write_struct(PNG_LIBPNG_VER_STRING, NULL, NULL, NULL);
    if (png == NULL) {
        fclose(fp);
        return 0;
    }
    info = png_create_info_struct(png);
    if (info == NULL || setjmp(png_jmpbuf(png))) {
        png_destroy_write_struct(&png, info != NULL ? &info : NULL);
        fclose(fp);
        return 0;
    }
    png_init_io(png, fp);
    png_set_IHDR(png, info, (png_uint_32)width, (png_uint_32)height, 8,
                 PNG_COLOR_TYPE_RGB, PNG_INTERLACE_NONE, PNG_COMPRESSION_TYPE_DEFAULT,
                 PNG_FILTER_TYPE_DEFAULT);
    png_write_info(png, info);
    rows = malloc((size_t)height * sizeof(png_bytep));
    if (rows == NULL) {
        png_destroy_write_struct(&png, &info);
        fclose(fp);
        return 0;
    }
    for (y = 0; y < height; y++) {
        rows[y] = (png_bytep)(rgb + (size_t)(height - 1 - y) * (size_t)width * 3);
    }
    png_write_image(png, rows);
    png_write_end(png, info);
    ok = 1;
    free(rows);
    png_destroy_write_struct(&png, &info);
    fclose(fp);
    return ok;
}

static int varied(const unsigned char *rgb, int count) {
    unsigned long bins[512] = {0};
    int i;
    int used = 0;
    if (count < 16) {
        return 0;
    }
    for (i = 0; i < count; i += 48) {
        unsigned v = (rgb[i] >> 5) | ((rgb[i + 1] >> 5) << 3) | ((rgb[i + 2] >> 5) << 6);
        bins[v]++;
    }
    for (i = 0; i < 512; i++) {
        if (bins[i] >= 4) {
            used++;
        }
    }
    return used >= 2;
}

static void capture(void) {
    void *(*current)(void) = dlsym(RTLD_NEXT, "eglGetCurrentContext");
    void (*geti)(GLenum, GLint *) = dlsym(RTLD_NEXT, "glGetIntegerv");
    void (*readpx)(GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, GLvoid *) =
        dlsym(RTLD_NEXT, "glReadPixels");
    void (*pack)(GLenum, GLint) = dlsym(RTLD_NEXT, "glPixelStorei");
    void (*readbuf)(GLenum) = dlsym(RTLD_NEXT, "glReadBuffer");
    if (current != NULL && current() == NULL) {
        static int noted;
        if (!noted) {
            fprintf(stderr, "vesta_offscreen: no egl context\n");
            noted = 1;
        }
        return;
    }
    GLint vp[4];
    unsigned char *rgb;
    int width;
    int height;
    int count;
    if (geti == NULL || readpx == NULL || saved || output_path[0] == '\0') {
        return;
    }
    geti(GL_VIEWPORT, vp);
    width = vp[2];
    height = vp[3];
    if (width < target_dimension("VESTA_OFFSCREEN_WIDTH", 3200) ||
        height < target_dimension("VESTA_OFFSCREEN_HEIGHT", 2400) || width > 4096 || height > 4096) {
        static int noted_size;
        if (!noted_size) {
            fprintf(stderr, "vesta_offscreen: viewport %dx%d\n", width, height);
            noted_size = 1;
        }
        return;
    }
    good_swaps++;
    if (good_swaps < 8) {
        return;
    }
    count = width * height * 3;
    rgb = malloc((size_t)count);
    if (rgb == NULL) {
        return;
    }
    if (pack != NULL) {
        pack(GL_PACK_ALIGNMENT, 1);
    }
    if (readbuf != NULL) {
        readbuf(GL_BACK);
    }
    readpx(vp[0], vp[1], width, height, GL_RGB, GL_UNSIGNED_BYTE, rgb);
    if (!varied(rgb, count)) {
        free(rgb);
        return;
    }
    if (!write_png(output_path, rgb, width, height)) {
        fprintf(stderr, "vesta_offscreen: failed to write %s\n", output_path);
        free(rgb);
        return;
    }
    fprintf(stderr, "vesta_offscreen: wrote %s %dx%d\n", output_path, width, height);
    free(rgb);
    saved = 1;
    exit(0);
}

int _Z14parse_cmd_linePPci(char **argv, int argc) {
    const char *out;
    if (real_parse == NULL) {
        real_parse = dlsym(RTLD_NEXT, "_Z14parse_cmd_linePPci");
    }
    out = getenv("VESTA_OFFSCREEN_OUTPUT");
    if (!armed && out != NULL && out[0] != '\0') {
        armed = 1;
        strncpy(output_path, out, sizeof output_path - 1);
        start_watchdog();
        /* Running commands here returns 0 and skips the GL window.
         * Returning 1 lets the GUI create the scene, then run them. */
        return 1;
    }
    return real_parse != NULL ? real_parse(argv, argc) : 1;
}

void gtk_widget_show(void *widget) {
    if (real_show == NULL) {
        real_show = dlsym(RTLD_NEXT, "gtk_widget_show");
    }
    if (output_path[0] != '\0') start_pump(widget);
    if (output_path[0] != '\0' && hide_enabled()) {
        hide_window(widget);
    }
    if (real_show != NULL) {
        real_show(widget);
    }
}

void gtk_widget_show_all(void *widget) {
    if (real_show_all == NULL) {
        real_show_all = dlsym(RTLD_NEXT, "gtk_widget_show_all");
    }
    if (output_path[0] != '\0') start_pump(widget);
    if (output_path[0] != '\0' && hide_enabled()) {
        hide_window(widget);
    }
    if (real_show_all != NULL) {
        real_show_all(widget);
    }
}

void gtk_window_present(void *widget) {
    if (real_present == NULL) {
        real_present = dlsym(RTLD_NEXT, "gtk_window_present");
    }
    if (output_path[0] != '\0') start_pump(widget);
    if (output_path[0] != '\0' && hide_enabled()) {
        hide_window(widget);
    }
    if (real_present != NULL) {
        real_present(widget);
    }
}

unsigned int eglSwapBuffers(void *dpy, void *surface) {
    static unsigned int (*real_egl_swap)(void *, void *);
    static int logged;
    if (real_egl_swap == NULL) {
        real_egl_swap = dlsym(RTLD_NEXT, "eglSwapBuffers");
    }
    if (!logged) {
        fprintf(stderr, "vesta_offscreen: eglSwapBuffers\n");
        logged = 1;
    }
    capture();
    return real_egl_swap != NULL ? real_egl_swap(dpy, surface) : 0;
}

void glXSwapBuffers(Display *dpy, GLXDrawable drawable) {
    if (real_swap == NULL) {
        real_swap = dlsym(RTLD_NEXT, "glXSwapBuffers");
    }
    capture();
    if (real_swap != NULL) {
        real_swap(dpy, drawable);
    }
}
