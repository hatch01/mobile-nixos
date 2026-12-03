#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
#include <time.h>

#define IPC_PHYS        0xF0000000UL
#define IPC_MAP_SIZE    0x00400000UL

#define IPC_MAGIC       0x000
#define IPC_ACCESS      0x004
#define IPC_RAW_TX_HEAD 0x018
#define IPC_RAW_TX_TAIL 0x01C
#define IPC_RAW_RX_HEAD 0x020
#define IPC_RAW_RX_TAIL 0x024
#define IPC_AP2CP_MSG   0x400
#define IPC_CP2AP_MSG   0x404
#define IPC_BOOTLOG     0xC00

#define RAW_TX_BASE     0x003000U
#define RAW_TX_SIZE     0x1FD000U
#define RAW_RX_BASE     0x200000U
#define RAW_RX_SIZE     0x200000U

#define BOOT_CH         0xD7U
#define MEM_BOOT_MAGIC  0x424F4F54U

static volatile uint32_t *ipc;
static volatile uint32_t *db;

static inline uint32_t r32(uint32_t off) {
    uint32_t v = ipc[off >> 2];
    __asm__ volatile("dmb ld" ::: "memory");
    return v;
}

static inline void w32(uint32_t off, uint32_t val) {
    __asm__ volatile("dmb st" ::: "memory");
    ipc[off >> 2] = val;
}

static inline void ring_db(uint32_t val) {
    __asm__ volatile("dsb st" ::: "memory");
    db[0] = val;
}

static double now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void write_ring_words(const uint32_t *words, uint32_t nwords, int notify) {
    uint32_t nbytes = nwords * 4;
    uint32_t head = r32(IPC_RAW_TX_HEAD);
    while (1) {
        uint32_t tail = r32(IPC_RAW_TX_TAIL);
        uint32_t free_b = (tail + RAW_TX_SIZE - head - 4) % RAW_TX_SIZE;
        if (free_b >= nbytes)
            break;
        usleep(100);
    }
    uint32_t base_w = RAW_TX_BASE >> 2;
    uint32_t size_w = RAW_TX_SIZE >> 2;
    uint32_t head_w = head >> 2;
    for (uint32_t i = 0; i < nwords; i++) {
        ipc[base_w + head_w] = words[i];
        head_w++;
        if (head_w >= size_w)
            head_w = 0;
    }
    w32(IPC_RAW_TX_HEAD, head_w << 2);
    if (notify) {
        w32(IPC_AP2CP_MSG, 0x82);
        ring_db(0x10000);
    }
}

static void tx_cmd(uint32_t cmd) {
    uint32_t w[2];
    w[0] = 0xF8U | (BOOT_CH << 8) | (8U << 16);
    w[1] = cmd;
    write_ring_words(w, 2, 1);
}

static int rx_cmd(uint32_t *out, double timeout_s) {
    double t0 = now_sec();
    uint32_t base_w = RAW_RX_BASE >> 2;
    uint32_t size_w = RAW_RX_SIZE >> 2;
    while (now_sec() - t0 < timeout_s) {
        uint32_t head = r32(IPC_RAW_RX_HEAD);
        uint32_t tail = r32(IPC_RAW_RX_TAIL);
        uint32_t avail = (head + RAW_RX_SIZE - tail) % RAW_RX_SIZE;
        if (avail >= 8) {
            uint32_t tail_w = tail >> 2;
            uint32_t w0 = ipc[base_w + tail_w];
            uint32_t w1 = ipc[base_w + ((tail_w + 1) % size_w)];
            uint32_t total = (w0 >> 16) & 0xFFFF;
            if (total < 8) total = 8;
            w32(IPC_RAW_RX_TAIL, (tail + total) % RAW_RX_SIZE);
            *out = w1;
            return 0;
        }
        usleep(200);
    }
    return -1;
}

static int send_stage(uint32_t stage, const char *name, const uint8_t *data, uint32_t size) {
    double t0 = now_sec();
    uint32_t req = 0x9000U | (stage << 8);
    uint32_t exp = 0xA000U | (stage << 8);
    uint32_t resp = 0;

    tx_cmd(req);
    if (rx_cmd(&resp, 5.0) != 0 || resp != exp) {
        fprintf(stderr, "[UDL] Stage %u (%s) START fail: got 0x%08x exp 0x%08x\n", stage, name, resp, exp);
        return -1;
    }

    uint32_t num_frames = (size + 2047U) / 2048U;
    uint32_t cmd_data = 0x9001U | (stage << 8);
    uint32_t frm[520]; /* max 2080 bytes */
    uint32_t off = 0;

    for (uint32_t curr = 1; curr <= num_frames; curr++) {
        uint32_t clen = size - off;
        if (clen > 2048U) clen = 2048U;
        uint32_t sipc_len = 4U + 16U + clen;
        uint32_t padded = (sipc_len + 7U) & ~7U;
        uint32_t nwords = padded >> 2;

        frm[0] = 0xF8U | (BOOT_CH << 8) | (sipc_len << 16);
        frm[1] = cmd_data;
        frm[2] = num_frames;
        frm[3] = curr;
        frm[4] = clen;
        /* zero tail word(s) for padding */
        frm[nwords - 1] = 0;
        if (nwords >= 2) frm[nwords - 2] = 0;
        memcpy(&frm[5], data + off, clen);

        write_ring_words(frm, nwords, (curr == num_frames || (curr & 127U) == 0));
        off += clen;
    }

    uint32_t exp_data = 0xA001U | (stage << 8);
    if (rx_cmd(&resp, 15.0) != 0 || resp != exp_data) {
        fprintf(stderr, "[UDL] Stage %u (%s) DATA ACK fail: got 0x%08x exp 0x%08x\n", stage, name, resp, exp_data);
        return -1;
    }

    tx_cmd(0x900DU | (stage << 8));
    uint32_t exp_done = 0xA00DU | (stage << 8);
    if (rx_cmd(&resp, 15.0) != 0 || resp != exp_done) {
        fprintf(stderr, "[UDL] Stage %u (%s) DONE fail: got 0x%08x exp 0x%08x\n", stage, name, resp, exp_done);
        return -1;
    }

    printf("[UDL] Stage %u (%-4s, %8u B, %5u frames) OK in %.2fs\n",
           stage, name, size, num_frames, now_sec() - t0);
    fflush(stdout);
    return 0;
}

struct toc_entry {
    char name[12];
    uint32_t b_off;
    uint32_t m_off;
    uint32_t size;
    uint32_t crc;
    uint32_t id;
};

int main(int argc, char **argv) {
    int fd_mem = open("/dev/mem", O_RDWR);
    if (fd_mem < 0) { perror("open /dev/mem"); return 1; }
    ipc = mmap(NULL, IPC_MAP_SIZE, PROT_READ | PROT_WRITE, MAP_SHARED, fd_mem, IPC_PHYS);
    if (ipc == MAP_FAILED) { perror("mmap ipc"); return 1; }

    if (argc > 1 && strcmp(argv[1], "--prep") == 0) {
        for (uint32_t i = 0; i < (0x1000 >> 2); i++)
            ipc[i] = 0;
        w32(IPC_MAGIC, MEM_BOOT_MAGIC);
        w32(IPC_ACCESS, 1);
        printf("[UDL] Prep done: IPC zeroed & MAGIC=0x%08x\n", r32(IPC_MAGIC));
        return 0;
    }

    int fd_bar = open("/sys/bus/pci/devices/0001:01:00.0/resource0", O_RDWR | O_SYNC);
    if (fd_bar < 0) { perror("open resource0"); return 1; }
    db = mmap(NULL, 0x1000, PROT_READ | PROT_WRITE, MAP_SHARED, fd_bar, 0x60000);
    if (db == MAP_FAILED) { perror("mmap db"); return 1; }

    int fd_radio = open("/dev/disk/by-partlabel/radio", O_RDONLY);
    if (fd_radio < 0) { perror("open radio"); return 1; }
    uint8_t toc_buf[800];
    if (pread(fd_radio, toc_buf, 800, 0) != 800) { perror("read toc"); return 1; }
    struct toc_entry *toc = (struct toc_entry *)toc_buf;

    double t0 = now_sec();
    if (send_stage(1, "TOC", toc_buf, 800) != 0) return 2;

    for (uint32_t st = 2; st <= 5; st++) {
        uint32_t sz = toc[st].size;
        uint8_t *buf = malloc(sz);
        if (!buf) { perror("malloc"); return 3; }
        if (strncmp(toc[st].name, "NV", 2) == 0) {
            int fd_nv = open("/root/modem-private/nv_data.bin", O_RDONLY);
            if (fd_nv < 0) { perror("open nv_data.bin"); return 4; }
            ssize_t r = read(fd_nv, buf, sz);
            close(fd_nv);
            if (r != (ssize_t)sz) { fprintf(stderr, "short NV read %zd != %u\n", r, sz); return 4; }
        } else {
            ssize_t r = pread(fd_radio, buf, sz, toc[st].b_off);
            if (r != (ssize_t)sz) { fprintf(stderr, "short %s read %zd != %u\n", toc[st].name, r, sz); return 4; }
        }
        int rc = send_stage(st, toc[st].name, buf, sz);
        free(buf);
        if (rc != 0) return 5;
    }

    printf("[UDL] Sending BOOT_DONE (0x9F00)...\n");
    fflush(stdout);
    tx_cmd(0x9F00U);
    uint32_t resp = 0;
    if (rx_cmd(&resp, 10.0) != 0) {
        fprintf(stderr, "[UDL] BOOT_DONE timeout\n");
        return 6;
    }
    printf("[UDL] BOOT_DONE resp: 0x%08x (exp 0x0000af00) total %.2fs\n", resp, now_sec() - t0);
    return 0;
}
