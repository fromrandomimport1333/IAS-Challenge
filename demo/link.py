"""A plain TCP relay between the server and the broker, for the demo's "link lost" take.

    python3 link.py 1885 127.0.0.1 1883

The server connects to :1885 and the relay passes every byte to the broker. Stopping the relay closes
the server's connection exactly as a stopped broker or a dropped link would. The simulated tank keeps
its own direct connection to the broker, like the real node on the farm network.
"""
import asyncio, sys


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def main(listen_port: int, host: str, port: int) -> None:
    async def handle(client_r, client_w):
        try:
            broker_r, broker_w = await asyncio.open_connection(host, port)
        except OSError:
            client_w.close()
            return
        await asyncio.gather(pipe(client_r, broker_w), pipe(broker_r, client_w))

    server = await asyncio.start_server(handle, "127.0.0.1", listen_port)
    print(f"link :{listen_port} -> {host}:{port}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main(int(sys.argv[1]), sys.argv[2], int(sys.argv[3])))
    except KeyboardInterrupt:
        pass
