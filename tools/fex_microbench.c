/* x86-64 microbenchmark for comparing FEX builds (workloads and protocol: perf_ab_micro.py).
 * Usage: fex_microbench syscall|jit|compute N    Output: "<workload> <N> <seconds> <check>"
 * Freestanding (no libc, raw system calls), so the static ELF runs under FEX without a rootfs. */
typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long u64;

static long syscall6(long number, long a, long b, long c, long d, long e, long f)
{
    long result;
    register long r10 __asm__("r10") = d;
    register long r8 __asm__("r8") = e;
    register long r9 __asm__("r9") = f;
    __asm__ volatile("syscall" : "=a"(result)
                     : "a"(number), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8), "r"(r9)
                     : "rcx", "r11", "memory");
    return result;
}

static u64 run_syscall(u64 count)
{
    u64 succeeded = 0;
    for (u64 i = 0; i < count; i++)
        succeeded += syscall6(110 /* getppid */, 0, 0, 0, 0, 0, 0) >= 0;
    return succeeded;
}

/* Each function is "mov eax, edi", sixteen pseudo-random "add/xor eax, imm32", "ret". All of them are written
 * first and then called once each, so FEX has to translate N new functions (not to cope with code being
 * rewritten next to code that already ran). */
static u64 run_jit(u64 count)
{
    u8 *code = (u8 *)syscall6(9 /* mmap */, 0, (long)count * 128, 7 /* RWX */, 0x22 /* ANON */, -1, 0);
    u32 seed = 12345;
    long total = 0;
    for (u64 i = 0; i < count; i++) {
        u8 *cursor = code + i * 128;
        *cursor++ = 0x89;
        *cursor++ = 0xf8;
        for (int op = 0; op < 16; op++) {
            seed = seed * 1103515245u + 12345u;
            *cursor++ = (seed >> 4) & 1 ? 0x35 : 0x05;
            *(u32 *)cursor = seed >> 8;
            cursor += 4;
        }
        *cursor = 0xc3;
    }
    for (u64 i = 0; i < count; i++)
        total += ((int (*)(int))(code + i * 128))((int)i);
    return (u64)total;
}

static u64 run_compute(u64 rounds)
{
    static u32 array[1 << 20]; /* 4 MiB */
    u64 ascents = 0;
    for (u64 round = 0; round < rounds; round++) {
        u32 x = (u32)round * 2654435761u;
        for (int i = 0; i < 1 << 20; i++) {
            x ^= x << 13;
            x ^= x >> 17;
            x ^= x << 5;
            ascents += i > 0 && x > array[i - 1];
            array[i] = x;
        }
    }
    return ascents;
}

static char line[128], *out = line;

/* Appends `value` in decimal, zero padded to at least `width` digits. */
static void print(u64 value, int width)
{
    if (value >= 10 || width > 1)
        print(value / 10, width - 1);
    *out++ = (char)('0' + value % 10);
}

static u64 monotonic_ns(void)
{
    long now[2];
    syscall6(228 /* clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)now, 0, 0, 0, 0);
    return (u64)now[0] * 1000000000ul + (u64)now[1];
}

__attribute__((used)) void real_main(char **argv)
{
    u64 count = 0;
    u64 (*workload)(u64) = argv[1][0] == 's' ? run_syscall : argv[1][0] == 'j' ? run_jit : run_compute;
    for (const char *digit = argv[2]; *digit >= '0' && *digit <= '9'; digit++)
        count = count * 10 + (u64)(*digit - '0');
    u64 start = monotonic_ns();
    u64 check = workload(count);
    u64 elapsed = monotonic_ns() - start;
    for (const char *name = argv[1]; *name; name++)
        *out++ = *name;
    *out++ = ' ';
    print(count, 1);
    *out++ = ' ';
    print(elapsed / 1000000000ul, 1);
    *out++ = '.';
    print(elapsed % 1000000000ul, 9);
    *out++ = ' ';
    print(check, 1);
    *out++ = '\n';
    syscall6(1 /* write */, 1, (long)line, out - line, 0, 0, 0);
}

/* Entry point: real_main(argv), then exit_group(0). */
__asm__(".text\n.global _start\n_start:\n"
        "    xor %ebp, %ebp\n    lea 8(%rsp), %rdi\n    and $-16, %rsp\n"
        "    call real_main\n    xor %edi, %edi\n    mov $231, %eax\n    syscall\n");
