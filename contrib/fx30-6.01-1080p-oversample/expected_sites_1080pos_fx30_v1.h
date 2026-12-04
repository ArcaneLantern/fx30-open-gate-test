/* SPDX-License-Identifier: GPL-3.0-only */
/* ILME-FX30 FW 6.01: whole P32 Thumb-2 instructions, in file order.
 * A1/A2: LiveGetMode (LV/STBY). A3/A4: RecGetMode (REC).
 * Each pair changes the same drive mode in r6 and r1: 0x0b20 to 0x0820.
 * DMA rewrites full 4 KiB pages; only the site bytes may differ. */
#ifndef EXPECTED_SITES_1080POS_FX30_V1_H
#define EXPECTED_SITES_1080POS_FX30_V1_H
enum { SITE_COUNT = 4, SITE_PAGE_COUNT = 2 };
struct site { unsigned int addr, page; unsigned char stock[4], target[4]; };
static const unsigned int site_pages[SITE_PAGE_COUNT] = {0x0046b000, 0x00a7c000};
static const struct site expected_sites[SITE_COUNT] = {
    {0x00a7c2b8, 1, {0x4f, 0xf4, 0x32, 0x66}, {0x4f, 0xf4, 0x02, 0x66}}, /* A1 */
    {0x00a7c2bc, 1, {0x4f, 0xf4, 0x32, 0x61}, {0x4f, 0xf4, 0x02, 0x61}}, /* A2 */
    {0x0046bd9c, 0, {0x4f, 0xf4, 0x32, 0x66}, {0x4f, 0xf4, 0x02, 0x66}}, /* A3 */
    {0x0046bda0, 0, {0x4f, 0xf4, 0x32, 0x61}, {0x4f, 0xf4, 0x02, 0x61}}, /* A4 */
};
#endif
