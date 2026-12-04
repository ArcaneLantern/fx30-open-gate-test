/* SPDX-License-Identifier: GPL-3.0-only */
#include "../expected_sites_1080pos_fx30_v1.h"

#if LEVEL == 41
#define SECTION "== level 41: apply 1080p oversampling\n"
#define APPLY 1
#elif LEVEL == 42
#define SECTION "== level 42: put back stock 1080p\n"
#define APPLY 0
#else
#error "Build with LEVEL=41 or LEVEL=42"
#endif

typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned char u8;
enum { PAGE = 4096, LIMIT = 64, OPENAT = 56, CLOSE = 57, WRITE = 64,
       GETEUID = 175, MUNMAP = 215, MMAP = 222 };
extern u64 alloc(u32, u32 *) __asm__("_Z9dmm_allocjPj");
extern u64 release(u32) __asm__("_Z8dmm_freej");
extern u32 sen_dma_transfer(u32, u64, u64, u32);

#ifdef HOST_TEST
extern long sc(long, long, long, long, long, long, long);
static void barrier(void) {}
#else
static long sc(long n, long a, long b, long c, long d, long e, long f)
{
    register long x8 asm("x8") = n;
    register long x0 asm("x0") = a;
    register long x1 asm("x1") = b;
    register long x2 asm("x2") = c;
    register long x3 asm("x3") = d;
    register long x4 asm("x4") = e;
    register long x5 asm("x5") = f;
    asm volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory");
    return x0;
}
static void barrier(void) { asm volatile("dsb sy" ::: "memory"); }
#endif

struct output { long fd; u64 total; int failed; };
static void text(struct output *o, const char *s)
{
    u64 n = 0;
    while (s[n]) ++n;
    while (n && !o->failed) {
        long w = sc(WRITE, o->fd, (long)s, n, 0, 0, 0);
        if (w == -4) continue; /* EINTR */
        if (w <= 0 || (u64)w > n) { o->failed = 1; break; }
        o->total += w; n -= w; s += w;
    }
}
static void decimal(struct output *o, u64 n)
{
    char buf[21];
    unsigned i = 20;
    buf[i] = 0;
    do { buf[--i] = (char)('0' + n % 10); } while ((n /= 10) != 0);
    text(o, buf + i);
}
static void note(struct output *o, const char *msg, unsigned p, const char *tail)
{
    unsigned a = site_pages[p];
    char buf[] = "0x00000000";
    for (unsigned i = 10; i > 2;) { buf[--i] = "0123456789abcdef"[a & 15]; a >>= 4; }
    text(o, msg); text(o, buf); text(o, tail);
}

struct dma { u64 phys; volatile u8 *buf; };
static __attribute__((noinline)) int read_page(struct dma *d, u32 page, u8 *capture, const u8 *compare)
{
    /* Complement every expected byte to catch silent short/no-op DMA. */
    for (unsigned i = 0; i < PAGE; ++i) d->buf[i] = compare ? (u8)~compare[i] : 0xa5;
    barrier();
    u32 rc = sen_dma_transfer(0, page, d->phys, PAGE);
    barrier();
    if (rc) return 0;
    for (unsigned i = 0; i < PAGE; ++i) {
        u8 b = d->buf[i];
        if (compare && b != compare[i]) return 0;
        if (capture) capture[i] = b;
    }
    return 1;
}
static __attribute__((noinline)) int write_page(struct dma *d, u32 page, const u8 *image)
{
    for (unsigned i = 0; i < PAGE; ++i) d->buf[i] = image[i];
    barrier();
    u32 rc = sen_dma_transfer(1, d->phys, page, PAGE);
    barrier();
    return rc == 0;
}

static int validate(struct output *o, const struct site *s, unsigned n)
{
    u32 unique[LIMIT];
    unsigned np = 0;
    for (unsigned i = 0; i < n; ++i) {
        u32 a = s[i].addr & ~(u32)(PAGE - 1);
        unsigned j = 0;
        while (j < np && a != unique[j]) ++j;
        if (j == np) {
            if (np == LIMIT) {
                text(o, "!! more than 64 unique CP pages; nothing is written\nNOT DONE: page limit\n");
                return 0;
            }
            unique[np++] = a;
        }
    }
    if (np != SITE_PAGE_COUNT || n != SITE_COUNT) goto invalid;
    for (unsigned i = 0; i < n; ++i) {
        if (s[i].page >= SITE_PAGE_COUNT || (s[i].addr & 3) ||
            (s[i].addr & ~(u32)(PAGE - 1)) != site_pages[s[i].page]) goto invalid;
        for (unsigned j = 0; j < i; ++j) if (s[i].addr == s[j].addr) goto invalid;
    }
    return 1;
invalid:
    text(o, "!! invalid site metadata; nothing is written\nNOT DONE: invalid patch plan\n");
    return 0;
}

static u8 before[SITE_PAGE_COUNT][PAGE], expected[SITE_PAGE_COUNT][PAGE];
static void transact(struct output *o, struct dma *d, const struct site *s)
{
    int stock = 1, target = 1;
    unsigned touched = 0;
    for (unsigned p = 0; p < SITE_PAGE_COUNT; ++p) {
        if (!read_page(d, site_pages[p], before[p], 0) || !read_page(d, site_pages[p], 0, before[p])) {
            note(o, "!! DMA precheck failed at ", p, "; nothing is written\n");
            text(o, "NOT DONE: precheck failed\n");
            return;
        }
        for (unsigned i = 0; i < PAGE; ++i) expected[p][i] = before[p][i];
    }
    for (unsigned j = 0; j < SITE_COUNT; ++j) for (unsigned i = 0; i < 4; ++i) {
        unsigned offset = (s[j].addr & (PAGE - 1)) + i;
        u8 b = before[s[j].page][offset];
        stock &= b == s[j].stock[i]; target &= b == s[j].target[i];
        expected[s[j].page][offset] = APPLY ? s[j].target[i] : s[j].stock[i];
    }
    if (!stock && !target) {
        text(o, "!! mixed or unexpected site bytes; nothing is written\nNOT DONE: global precheck refused\n");
        return;
    }
    if (APPLY ? target : stock) {
        text(o, APPLY ? "NOTHING TO DO: every site already holds the target bytes\n" :
                        "NOTHING TO DO: every site already holds the stock bytes\n");
        return;
    }
    for (unsigned p = 0; p < SITE_PAGE_COUNT; ++p) {
        if (!read_page(d, site_pages[p], 0, before[p])) {
            note(o, "!! pre-write page comparison failed at ", p, touched ? "\n" : "; nothing is written\n");
            goto undo;
        }
        /* A failed DMA may have written part of this page. */
        touched = p + 1;
        if (!write_page(d, site_pages[p], expected[p])) {
            note(o, "!! DMA write failed at ", p, "\n");
            goto undo;
        }
        if (!read_page(d, site_pages[p], 0, expected[p])) {
            note(o, "!! full-page readback failed at ", p, "\n");
            goto undo;
        }
    }
    text(o, APPLY ? "DONE: every site holds the target bytes; 2 full pages verified\n" :
                    "DONE: every site holds the stock bytes; 2 full pages verified\n");
    return;
undo:;
    int incomplete = 0;
    unsigned count = touched;
    while (touched) {
        unsigned p = --touched;
        /* Restore the verified entry state, even for a failed putback. */
        int wrote = write_page(d, site_pages[p], before[p]);
        int verified = read_page(d, site_pages[p], 0, before[p]);
        if (!wrote || !verified) {
            incomplete = 1;
            note(o, "!! UNDO INCOMPLETE at ", p, "\n");
        }
    }
    text(o, incomplete ? "NOT DONE: battery pull required\n" : count ?
            "NOT DONE: original pages restored and verified\n" : "NOT DONE: no CP write attempted\n");
}

static void run_step(const struct site *sites, unsigned n)
{
    struct output o = {sc(OPENAT, -100, (long)"/tmp_wbshd/readcheck_result.txt", 0xc1, 0644, 0, 0), 0, 0};
    if (o.fd < 0) return; /* O_EXCL: existing result means no side effects */
    text(&o, "readcheck 1 level "); decimal(&o, LEVEL);
    text(&o, "\neuid "); decimal(&o, (u32)sc(GETEUID, 0, 0, 0, 0, 0, 0));
    text(&o, "\n" SECTION);
    if (!o.failed && validate(&o, sites, n)) {
        u32 h = 0;
        u64 phys = alloc(PAGE, &h);
        if (!phys) text(&o, "!! DMA allocation failed; nothing is written\nNOT DONE: allocation\n");
        else {
            if (!(phys & 63) && phys >= 0x400000000UL && phys <= 0x500000000UL - PAGE) {
                long fd = sc(OPENAT, -100, (long)"/dev/mem", 0x101002, 0, 0, 0);
                if (fd >= 0) {
                    u64 lead = phys & (PAGE - 1), len = (lead + PAGE + PAGE - 1) & ~(u64)(PAGE - 1);
                    long map = sc(MMAP, 0, len, 3, 1, fd, phys - lead);
                    if (map >= 0) {
                        struct dma d = {phys, (volatile u8 *)map + lead};
                        transact(&o, &d, sites);
                        sc(MUNMAP, map, len, 0, 0, 0, 0);
                    } else text(&o, "!! DMA buffer mapping failed; nothing is written\nNOT DONE: mmap\n");
                    sc(CLOSE, fd, 0, 0, 0, 0, 0);
                } else text(&o, "!! cannot open /dev/mem; nothing is written\nNOT DONE: buffer unavailable\n");
            } else text(&o, "!! invalid DMA buffer address; nothing is written\nNOT DONE: DMM address\n");
            release(h);
        }
    }
    text(&o, "== done, bytes written before this line: ");
    decimal(&o, o.total); /* Offset of the first digit, after the prefix. */
    text(&o, "\n");
    sc(CLOSE, o.fd, 0, 0, 0, 0, 0);
}

#ifndef HOST_TEST
__attribute__((constructor)) static void go(void)
{
    const struct site *sites = expected_sites;
    /* Keep the full table in ELF so a reviewer can audit it byte-for-byte. */
    asm volatile("" : "+r"(sites));
    run_step(sites, SITE_COUNT);
}
#endif
