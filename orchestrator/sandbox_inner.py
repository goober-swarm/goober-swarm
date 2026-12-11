"""First process inside a task sandbox (#33): two small relays, then the Goober's command.

The sandbox has its own empty network namespace (loopback only). Two things cross it, both over one control socket
that the task runner hands in as an inherited descriptor (SOCK_SEQPACKET, messages of a byte or so plus descriptors):

  * --proxy-port: a local HTTP proxy address (127.0.0.1:3128). For each connection to it we ask the runner (b"E"+id)
    and get back (b"e"+id + a descriptor) a stream already connected to the runner's egress proxy, which refuses
    private, loopback and VM-internal addresses. So HTTP(S)_PROXY works and nothing else reaches out.
  * --serve-port: the runner accepts browser connections on the VM's 127.0.0.1:PORT and passes each one in (b"C" + a
    descriptor); we connect it to the dev server on our own 127.0.0.1:PORT. b"U" tells the runner it is listening.

The command gets no descriptor but stdout/stderr, and never the control socket. Its exit code becomes ours.
"""
import argparse
import asyncio
import itertools
import os
import socket
import struct
import sys

ASK_TIMEOUT = 15


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (OSError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            if writer.can_write_eof(): writer.write_eof()
        except OSError:
            pass


async def splice(a: socket.socket, b_reader=None, b_writer=None, b: socket.socket = None):
    ar, aw = await asyncio.open_connection(sock=a)
    if b is not None: b_reader, b_writer = await asyncio.open_connection(sock=b)
    try:
        await asyncio.gather(pipe(ar, b_writer), pipe(b_reader, aw))
    finally:
        aw.close()
        b_writer.close()


class Inner:
    def __init__(self, ctl: socket.socket, serve_port: int):
        self.ctl, self.serve_port = ctl, serve_port
        self.waiting = {}
        self.ids = itertools.count(1)
        self.gone = asyncio.Event()

    def on_ctl(self):
        try:
            msg, fds, _flags, _addr = socket.recv_fds(self.ctl, 16, 4)
        except BlockingIOError:
            return
        except OSError:
            msg, fds = b"", []
        if not msg:
            asyncio.get_running_loop().remove_reader(self.ctl)
            self.gone.set()
            return
        kind = msg[:1]
        if kind == b"e" and len(msg) == 5 and len(fds) == 1 and (fut := self.waiting.pop(msg[1:], None)):
            if not fut.done(): fut.set_result(fds.pop())
        elif kind == b"C" and len(fds) == 1 and self.serve_port:
            asyncio.ensure_future(self.to_server(socket.socket(fileno=fds.pop())))
        for fd in fds: os.close(fd)

    async def proxy_client(self, reader, writer):
        rid = struct.pack(">I", next(self.ids) & 0xFFFFFFFF)
        fut = asyncio.get_running_loop().create_future()
        self.waiting[rid] = fut
        try:
            self.ctl.send(b"E" + rid)
            fd = await asyncio.wait_for(fut, ASK_TIMEOUT)
        except (OSError, asyncio.TimeoutError):
            self.waiting.pop(rid, None)
            writer.close()
            return
        await splice(socket.socket(fileno=fd), reader, writer)

    async def to_server(self, conn: socket.socket):
        for host in ("127.0.0.1", "::1"):
            try:
                r, w = await asyncio.open_connection(host, self.serve_port)
                break
            except OSError:
                continue
        else:
            conn.close()
            return
        await splice(conn, r, w)

    async def watch_port(self):
        while True:
            for host in ("127.0.0.1", "::1"):
                try:
                    _r, w = await asyncio.open_connection(host, self.serve_port)
                    w.close()
                    self.ctl.send(b"U")
                    return
                except OSError:
                    pass
            await asyncio.sleep(0.5)


async def main(args) -> int:
    ctl = socket.socket(fileno=args.ctl)
    os.set_inheritable(ctl.fileno(), False)
    ctl.setblocking(False)
    inner = Inner(ctl, args.serve_port)
    loop = asyncio.get_running_loop()
    loop.add_reader(ctl, inner.on_ctl)
    env = dict(os.environ)
    if args.proxy_port:
        await asyncio.start_server(inner.proxy_client, "127.0.0.1", args.proxy_port)
    if args.serve_port:
        asyncio.ensure_future(inner.watch_port())
    proc = await asyncio.create_subprocess_exec(*args.command, stdin=asyncio.subprocess.DEVNULL, env=env,
                                                close_fds=True)
    waiter = asyncio.ensure_future(proc.wait())
    gone = asyncio.ensure_future(inner.gone.wait())
    await asyncio.wait({waiter, gone}, return_when=asyncio.FIRST_COMPLETED)
    if not waiter.done():   # the runner went away: stop
        proc.kill()
        await waiter
    code = proc.returncode
    return 128 - code if code < 0 else code


def parse(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--ctl", type=int, required=True)
    p.add_argument("--proxy-port", type=int, default=0)
    p.add_argument("--serve-port", type=int, default=0)
    p.add_argument("command", nargs=argparse.REMAINDER)
    args = p.parse_args(argv)
    if args.command[:1] == ["--"]: args.command = args.command[1:]
    if not args.command: p.error("no command")
    return args


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse(sys.argv[1:]))))
