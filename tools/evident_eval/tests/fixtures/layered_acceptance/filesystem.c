#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int failure(const char *operation) {
    fprintf(stderr, "filesystem-error:%s:errno=%d\n", operation, errno);
    return 1;
}
int main(void) {
    const char payload[] = "stable-data";
    char readback[32] = {0}, target[32] = {0};
    struct stat info;
    if (chdir("/work")) return failure("chdir-work");
    if (mkdir("data", 0755)) return failure("mkdir-data");
    if (mkdir("data/dir", 0755)) return failure("mkdir-dir");
    int fd = open("data/dir/input", O_WRONLY|O_CREAT|O_EXCL, 0644);
    if (fd < 0) return failure("open-write");
    if (write(fd, payload, sizeof(payload)-1) != sizeof(payload)-1) return failure("write");
    if (close(fd)) return failure("close-write");
    if (symlink("dir/input", "data/link")) return failure("symlink");
    if (lstat("data/link", &info) || !S_ISLNK(info.st_mode)) return failure("lstat");
    if (readlink("data/link", target, sizeof(target)) != 9 || memcmp(target,"dir/input",9)) return failure("readlink");
    fd = open("data/link", O_RDONLY);
    if (fd < 0) return failure("open-read");
    if (read(fd, readback, sizeof(readback)) != sizeof(payload)-1 || memcmp(readback,payload,sizeof(payload)-1)) return failure("read");
    if (fstat(fd,&info) || !S_ISREG(info.st_mode) || info.st_size != sizeof(payload)-1) return failure("fstat");
    if (close(fd)) return failure("close-read");
    puts("filesystem-ok:stable-data");
    return 0;
}
