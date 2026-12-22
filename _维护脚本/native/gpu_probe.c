/* gpu_probe.c -- native launcher helper for the llama.cpp deploy kit.
 *
 * Replaces the slow subprocess chain inside StartModel.bat:
 *   launch     -> detached CreateProcess (was: powershell + WScript.Shell.Run + cmd /c)
 *   wait-ready -> in-process /health poll (250 ms) + pid-alive + log OOM scan
 *                 (was: curl + tasklist spawned every 5 s)
 *   probe      -> NVML one-shot VRAM sample (was: nvidia-smi spawn, 0.5-1.2 s)
 *   wait-free  -> NVML sampling loop (was: nvidia-smi spawned every 2 s)
 *   selftest   -> NVML vs nvidia-smi parity + functional smokes
 *
 * All output is ASCII key=value lines suitable for cmd's for /f.
 * Exit codes: 0 success/ready, 1 NVML/launch failure, 2 dead+OOM,
 *             3 dead-other, 4 timeout.
 * NVML is loaded dynamically from System32 so no SDK is needed to build.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#pragma comment(lib, "ws2_32.lib")

/* ---------------------------------------------------------------- NVML */
typedef unsigned long long ull;
typedef struct { ull total, free_, used; } NvmlMem;
static HMODULE g_nvml;
static int   (*nInit)(void);
static int   (*nShut)(void);
static int   (*nHandle)(int, void **);
static int   (*nMem)(void *, NvmlMem *);
static int   (*nName)(void *, char *, unsigned int);

static int nvml_open(void)
{
    if (g_nvml) return 0;
    const char *cands[] = {
        "C:\\Windows\\System32\\nvml.dll",
        "nvml.dll",
        "C:\\Program Files\\NVIDIA Corporation\\NVSMI\\nvml.dll",
        NULL
    };
    for (int i = 0; cands[i]; i++) {
        g_nvml = LoadLibraryA(cands[i]);
        if (g_nvml) break;
    }
    if (!g_nvml) return -1;
    nInit   = (void *)GetProcAddress(g_nvml, "nvmlInit_v2");
    nShut   = (void *)GetProcAddress(g_nvml, "nvmlShutdown");
    nHandle = (void *)GetProcAddress(g_nvml, "nvmlDeviceGetHandleByIndex_v2");
    nMem    = (void *)GetProcAddress(g_nvml, "nvmlDeviceGetMemoryInfo");
    nName   = (void *)GetProcAddress(g_nvml, "nvmlDeviceGetName");
    if (!nInit || !nShut || !nHandle || !nMem) return -2;
    if (nInit() != 0) return -3;
    return 0;
}

static void nvml_close(void)
{
    if (g_nvml && nShut) nShut();
}

/* first CUDA-visible device = NVML index 0 (single-GPU consumer kit) */
static int nvml_first(void **dev, char *namebuf, unsigned nbuf, NvmlMem *m)
{
    if (nvml_open() != 0) return -1;
    if (nHandle(0, dev) != 0) return -2;
    if (nMem(*dev, m) != 0) return -3;
    if (nName && namebuf && nbuf) {
        if (nName(*dev, namebuf, nbuf) != 0) namebuf[0] = 0;
    }
    return 0;
}

/* ------------------------------------------------------------- helpers */
static char *lcase_dup(const char *s)
{
    char *p = _strdup(s);
    for (char *q = p; q && *q; q++) *q = (char)tolower((unsigned char)*q);
    return p;
}

static int has_signature(const char *blob, size_t n)
{
    static const char *sigs[] = {
        "out of memory", "cuda error", "failed to allocate",
        "error loading model", "alloc_buffer", NULL
    };
    char *low = malloc(n + 1);
    if (!low) return 0;
    for (size_t i = 0; i < n; i++) low[i] = (char)tolower((unsigned char)blob[i]);
    low[n] = 0;
    int hit = 0;
    for (int i = 0; sigs[i] && !hit; i++)
        if (strstr(low, sigs[i])) hit = 1;
    free(low);
    return hit;
}

static int pid_alive(unsigned long pid)
{
    if (!pid) return 0;
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!h) return (GetLastError() == ERROR_ACCESS_DENIED) ? 1 : 0;
    DWORD code = 0;
    int alive = (GetExitCodeProcess(h, &code) && code == STILL_ACTIVE);
    CloseHandle(h);
    return alive;
}

/* incremental OOM scan of the server log; returns 1 on signature hit */
static int log_scan_oom(const char *path, ull *offset)
{
    HANDLE f = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           NULL, OPEN_EXISTING, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return 0;
    LARGE_INTEGER sz;
    if (!GetFileSizeEx(f, &sz)) { CloseHandle(f); return 0; }
    if ((ull)sz.QuadPart <= *offset) { CloseHandle(f); return 0; }
    SetFilePointer(f, (LONG)*offset, NULL, FILE_BEGIN);
    DWORD want = (DWORD)min((ull)sz.QuadPart - *offset, 4u << 20);
    char *buf = malloc(want);
    DWORD got = 0;
    int hit = 0;
    if (buf && ReadFile(f, buf, want, &got, NULL) && got) {
        hit = has_signature(buf, got);
        *offset += got;
    }
    free(buf);
    CloseHandle(f);
    return hit;
}

/* ------------------------------------------------------------- launch */
/* everything after "--" on our own command line is the child command line */
static int cmd_launch(int argc, char **argv)
{
    const char *logpath = NULL;
    int dash = 0;
    char *join = NULL;
    size_t jlen = 0;
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "--log")) { logpath = argv[++i]; continue; }
        if (!strcmp(argv[i], "--")) { dash = 1; continue; }
        if (!dash) continue;
        size_t n = strlen(argv[i]);
        char *nj = realloc(join, jlen + n + 2);
        if (!nj) return 1;
        join = nj;
        if (jlen) join[jlen++] = ' ';
        memcpy(join + jlen, argv[i], n);
        jlen += n;
        join[jlen] = 0;
    }
    if (!join || !logpath) {
        fprintf(stderr, "usage: launch --log PATH -- COMMAND...\n");
        free(join);
        return 1;
    }
    /* merge argv[2..] back to one string loses quoting of spaced args;
     * acceptable here: every deployed path/arg is space-free by design */
    /* handles MUST be inheritable or the child receives broken stdio */
    SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
    HANDLE hnul = CreateFileA("NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              &sa, OPEN_EXISTING, 0, NULL);
    HANDLE hlog = CreateFileA(logpath, GENERIC_WRITE, FILE_SHARE_READ,
                              &sa, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (hlog == INVALID_HANDLE_VALUE) {
        fprintf(stderr, "cannot open log: %s (err %lu)\n", logpath, GetLastError());
        if (hnul != INVALID_HANDLE_VALUE) CloseHandle(hnul);
        free(join);
        return 1;
    }
    STARTUPINFOEXA siex;
    PROCESS_INFORMATION pi;
    ZeroMemory(&siex, sizeof(siex));
    ZeroMemory(&pi, sizeof(pi));
    siex.StartupInfo.cb = sizeof(siex);
    siex.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    siex.StartupInfo.hStdInput  = (hnul != INVALID_HANDLE_VALUE) ? hnul : GetStdHandle(STD_INPUT_HANDLE);
    siex.StartupInfo.hStdOutput = hlog;
    siex.StartupInfo.hStdError  = hlog;
    /* Restrict inherited handles to NUL + log ONLY. Without this the child
     * inherits our stdout pipe (for /f's pipe!) and the batch loop blocks
     * forever waiting for pipe EOF even after we exit. */
    HANDLE inherit[2] = { siex.StartupInfo.hStdInput, hlog };
    SIZE_T asize = 0;
    InitializeProcThreadAttributeList(NULL, 1, 0, &asize);
    LPPROC_THREAD_ATTRIBUTE_LIST alist = (LPPROC_THREAD_ATTRIBUTE_LIST)HeapAlloc(
        GetProcessHeap(), 0, asize);
    DWORD launch_err = 0;
    BOOL ok = FALSE;
    if (alist && InitializeProcThreadAttributeList(alist, 1, 0, &asize) &&
        UpdateProcThreadAttribute(alist, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                  inherit, sizeof(inherit), NULL, NULL)) {
        siex.lpAttributeList = alist;
        DWORD flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
                    | EXTENDED_STARTUPINFO_PRESENT;
        ok = CreateProcessA(NULL, join, NULL, NULL, TRUE, flags,
                            NULL, NULL, &siex.StartupInfo, &pi);
        launch_err = GetLastError();
    } else {
        launch_err = GetLastError();
    }
    if (alist) DeleteProcThreadAttributeList(alist);
    HeapFree(GetProcessHeap(), 0, alist);
    if (hnul != INVALID_HANDLE_VALUE) CloseHandle(hnul);
    CloseHandle(hlog);
    if (!ok) {
        fprintf(stderr, "CreateProcess failed err=%lu\n", launch_err);
        free(join);
        return 1;
    }
    printf("%lu\n", pi.dwProcessId);
    fflush(stdout);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    free(join);
    return 0;
}

/* ---------------------------------------------------------- wait-ready */
static int g_ws = 0;

static int http_health(int port)
{
    WSADATA wsa;
    if (!g_ws) { WSAStartup(MAKEWORD(2, 2), &wsa); g_ws = 1; }
    SOCKET s = socket(AF_INET, SOCK_STREAM, 0);
    if (s == INVALID_SOCKET) return -1;
    DWORD nb = 1;
    ioctlsocket(s, FIONBIO, &nb);
    struct sockaddr_in a;
    ZeroMemory(&a, sizeof(a));
    a.sin_family = AF_INET;
    a.sin_port = htons((unsigned short)port);
    inet_pton(AF_INET, "127.0.0.1", &a.sin_addr);
    if (connect(s, (struct sockaddr *)&a, sizeof(a)) == SOCKET_ERROR) {
        if (WSAGetLastError() != WSAEWOULDBLOCK) { closesocket(s); return -1; }
        fd_set w;
        FD_ZERO(&w);
        FD_SET(s, &w);
        struct timeval tv = { 1, 500000 }; /* 1.5 s connect budget */
        if (select(0, NULL, &w, NULL, &tv) != 1) { closesocket(s); return -1; }
    }
    DWORD nb0 = 0;
    ioctlsocket(s, FIONBIO, &nb0);
    DWORD to = 1500;
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&to, sizeof(to));
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (const char *)&to, sizeof(to));
    const char *req = "GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n";
    if (send(s, req, (int)strlen(req), 0) == SOCKET_ERROR) { closesocket(s); return -1; }
    char line[64] = { 0 };
    int r = recv(s, line, sizeof(line) - 1, 0);
    closesocket(s);
    if (r < 12) return -1;
    if (strstr(line, " 200")) return 200;
    if (strstr(line, " 503")) return 503;
    return -1;
}

static int cmd_wait_ready(int argc, char **argv)
{
    int port = 35035, timeout_s = 480, progress_s = 10;
    unsigned long pid = 0;
    const char *logpath = NULL;
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "--port")) port = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--pid")) pid = strtoul(argv[++i], NULL, 10);
        else if (!strcmp(argv[i], "--timeout")) timeout_s = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--progress")) progress_s = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--log")) logpath = argv[++i];
    }
    if (!port) { fprintf(stderr, "usage: wait-ready --port N ...\n"); return 4; }
    ull off = 0;
    DWORD t0 = GetTickCount();
    DWORD last_prog = 0;
    int matched = 0;
    for (;;) {
        int code = http_health(port);
        if (code == 200) { printf("RESULT READY\n"); fflush(stdout); return 0; }
        if (logpath) matched |= log_scan_oom(logpath, &off);
        if (pid && !pid_alive(pid)) {
            printf("RESULT %s\n", matched ? "DEAD_OOM" : "DEAD");
            fflush(stdout);
            return matched ? 2 : 3;
        }
        DWORD el = (GetTickCount() - t0) / 1000;
        if (progress_s > 0 && el >= last_prog + (DWORD)progress_s && el) {
            fprintf(stderr, "WAIT %lu\n", (unsigned long)el);
            last_prog = el;
        }
        if (el >= (DWORD)timeout_s) {
            printf("RESULT TIMEOUT\n");
            fflush(stdout);
            return 4;
        }
        Sleep(250);
    }
}

/* --------------------------------------------------------------- probe */
static int cmd_probe(void)
{
    void *dev = NULL;
    NvmlMem m;
    char name[128] = { 0 };
    int rc = nvml_first(&dev, name, sizeof(name), &m);
    if (rc != 0) {
        fprintf(stderr, "NVML unavailable (%d)\n", rc);
        return 1;
    }
    printf("NAME=%s\nTOTAL=%llu\nUSED=%llu\nFREE=%llu\n",
           name, m.total >> 20, m.used >> 20, m.free_ >> 20);
    fflush(stdout);
    nvml_close();
    return 0;
}

/* ----------------------------------------------------------- wait-free */
static int cmd_wait_free(int argc, char **argv)
{
    int used_max = -1, free_min = -1, timeout_s = 8;
    for (int i = 2; i < argc; i++) {
        if (!strcmp(argv[i], "--used-max")) used_max = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--free-min")) free_min = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--timeout")) timeout_s = atoi(argv[++i]);
    }
    void *dev = NULL;
    NvmlMem m;
    char name[64];
    if (nvml_first(&dev, name, sizeof(name), &m) != 0) return 1;
    DWORD t0 = GetTickCount();
    for (;;) {
        if (nMem(dev, &m) != 0) return 1;
        unsigned used = (unsigned)(m.used >> 20), free = (unsigned)(m.free_ >> 20);
        if ((used_max < 0 || used <= (unsigned)used_max) &&
            (free_min < 0 || free >= (unsigned)free_min)) {
            printf("USED=%u\nFREE=%u\n", used, free);
            fflush(stdout);
            nvml_close();
            return 0;
        }
        if ((GetTickCount() - t0) / 1000 >= (DWORD)timeout_s) {
            printf("USED=%u\nFREE=%u\n", used, free);
            fflush(stdout);
            nvml_close();
            return 0; /* same as bat: continue with the last sample */
        }
        Sleep(500);
    }
}

/* ------------------------------------------------------------ selftest */
static int read_nvidia_smi(unsigned *used, unsigned *free)
{
    SECURITY_ATTRIBUTES sa = { sizeof(sa), NULL, TRUE };
    HANDLE rd, wr;
    if (!CreatePipe(&rd, &wr, &sa, 0)) return -1;
    STARTUPINFOA si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    ZeroMemory(&pi, sizeof(pi));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = wr;
    char cmd[MAX_PATH + 64];
    snprintf(cmd, sizeof(cmd), "nvidia-smi --query-gpu=memory.used,memory.free "
                               "--format=csv,noheader,nounits");
    char full[1024];
    snprintf(full, sizeof(full), "cmd /c %s", cmd);
    if (!CreateProcessA(NULL, full, NULL, NULL, TRUE, CREATE_NO_WINDOW,
                        NULL, NULL, &si, &pi)) {
        CloseHandle(rd); CloseHandle(wr);
        return -2;
    }
    CloseHandle(wr);
    char buf[256] = { 0 };
    DWORD got = 0;
    ReadFile(rd, buf, sizeof(buf) - 1, &got, NULL);
    CloseHandle(rd);
    WaitForSingleObject(pi.hProcess, 15000);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return sscanf(buf, "%u, %u", used, free) == 2 ? 0 : -3;
}

static int cmd_selftest(void)
{
    int fails = 0;
    /* 1) NVML vs nvidia-smi parity (skips cleanly when neither exists = CI) */
    void *dev = NULL;
    NvmlMem m;
    char name[128] = { 0 };
    int rc = nvml_first(&dev, name, sizeof(name), &m);
    unsigned u = 0, f = 0;
    int smi = read_nvidia_smi(&u, &f);
    if (rc == 0 && smi == 0) {
        unsigned nu = (unsigned)(m.used >> 20), nf = (unsigned)(m.free_ >> 20);
        int du = abs((int)nu - (int)u), df = abs((int)nf - (int)f);
        printf("PARITY used nvml=%u smi=%u delta=%u\n", nu, u, du);
        printf("PARITY free nvml=%u smi=%u delta=%u\n", nf, f, df);
        if (du > 64 || df > 64) { printf("FAIL parity delta > 64 MiB\n"); fails++; }
    } else if (rc != 0 && smi == 0) {
        printf("FAIL nvidia-smi present but NVML unavailable (%d)\n", rc);
        fails++;
    } else {
        printf("SKIP parity (no GPU telemetry here: rc=%d smi=%d)\n", rc, smi);
    }
    /* 2) pid_alive on ourselves */
    if (!pid_alive(GetCurrentProcessId())) { printf("FAIL pid_alive(self)\n"); fails++; }
    /* 3) wait-ready timeout smoke against a dead port */
    STARTUPINFOA si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    ZeroMemory(&pi, sizeof(pi));
    char exe[MAX_PATH];
    GetModuleFileNameA(NULL, exe, MAX_PATH);
    char cl[512];
    snprintf(cl, sizeof(cl), "\"%s\" wait-ready --port 1 --timeout 1 --progress 0", exe);
    if (CreateProcessA(NULL, cl, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
        WaitForSingleObject(pi.hProcess, 20000);
        DWORD code = 1;
        GetExitCodeProcess(pi.hProcess, &code);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        printf("SMOKE wait-ready dead-port exit=%lu (want 4)\n", code);
        if (code != 4) fails++;
    } else {
        printf("FAIL self spawn err=%lu\n", GetLastError());
        fails++;
    }
    printf(fails ? "SELFTEST FAIL %d\n" : "SELFTEST OK\n", fails);
    return fails ? 1 : 0;
}

/* ---------------------------------------------------------------- main */
int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "subcommands: launch wait-ready probe wait-free selftest\n"); return 1; }
    if (!strcmp(argv[1], "launch"))     return cmd_launch(argc, argv);
    if (!strcmp(argv[1], "wait-ready")) return cmd_wait_ready(argc, argv);
    if (!strcmp(argv[1], "probe"))      return cmd_probe();
    if (!strcmp(argv[1], "wait-free"))  return cmd_wait_free(argc, argv);
    if (!strcmp(argv[1], "selftest"))   return cmd_selftest();
    fprintf(stderr, "unknown subcommand: %s\n", argv[1]);
    return 1;
}
