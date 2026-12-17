#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <netdb.h>
#include <netinet/in.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>

static int is_blocked_ipv6(const struct sockaddr *addr) {
    if (!addr || addr->sa_family != AF_INET6) {
        return 0;
    }
    const struct sockaddr_in6 *sin6 = (const struct sockaddr_in6 *)addr;
    if (IN6_IS_ADDR_LOOPBACK(&sin6->sin6_addr) || IN6_IS_ADDR_V4MAPPED(&sin6->sin6_addr)) {
        return 0;
    }
    return 1;
}

int connect(int sockfd, const struct sockaddr *addr, socklen_t addrlen) {
    static int (*real_connect)(int, const struct sockaddr *, socklen_t) = NULL;
    if (!real_connect) {
        real_connect = dlsym(RTLD_NEXT, "connect");
    }
    if (is_blocked_ipv6(addr)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real_connect(sockfd, addr, addrlen);
}

ssize_t sendto(int sockfd, const void *buf, size_t len, int flags,
               const struct sockaddr *dest_addr, socklen_t addrlen) {
    static ssize_t (*real_sendto)(int, const void *, size_t, int,
                                  const struct sockaddr *, socklen_t) = NULL;
    if (!real_sendto) {
        real_sendto = dlsym(RTLD_NEXT, "sendto");
    }
    if (is_blocked_ipv6(dest_addr)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real_sendto(sockfd, buf, len, flags, dest_addr, addrlen);
}

ssize_t sendmsg(int sockfd, const struct msghdr *msg, int flags) {
    static ssize_t (*real_sendmsg)(int, const struct msghdr *, int) = NULL;
    if (!real_sendmsg) {
        real_sendmsg = dlsym(RTLD_NEXT, "sendmsg");
    }
    if (msg && is_blocked_ipv6((const struct sockaddr *)msg->msg_name)) {
        errno = ENETUNREACH;
        return -1;
    }
    return real_sendmsg(sockfd, msg, flags);
}

int getaddrinfo(const char *node, const char *service,
                const struct addrinfo *hints, struct addrinfo **res) {
    static int (*real_getaddrinfo)(const char *, const char *,
                                   const struct addrinfo *, struct addrinfo **) = NULL;
    if (!real_getaddrinfo) {
        real_getaddrinfo = dlsym(RTLD_NEXT, "getaddrinfo");
    }
    if (!node || strcmp(node, "::1") == 0) {
        return real_getaddrinfo(node, service, hints, res);
    }
    struct addrinfo patched;
    if (hints) {
        memcpy(&patched, hints, sizeof(patched));
        if (patched.ai_family == AF_UNSPEC || patched.ai_family == AF_INET6) {
            patched.ai_family = AF_INET;
        }
    } else {
        memset(&patched, 0, sizeof(patched));
        patched.ai_family = AF_INET;
    }
    return real_getaddrinfo(node, service, &patched, res);
}
