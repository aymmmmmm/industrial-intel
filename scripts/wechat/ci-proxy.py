import asyncio

async def connect(reader, writer):
    upstream = None
    try:
        header = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 10)
        first = header.split(b'\r\n',1)[0].decode('ascii').split()
        if first[:2] != ['CONNECT','servicewechat.com:443']:
            writer.write(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n');await writer.drain();return
        remote, upstream = await asyncio.wait_for(asyncio.open_connection('servicewechat.com',443),15)
        writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n');await writer.drain()
        async def relay(source, dest):
            while True:
                data=await source.read(65536)
                if not data:return
                dest.write(data);await dest.drain()
        tasks=[asyncio.create_task(relay(reader,upstream)),asyncio.create_task(relay(remote,writer))]
        done,pending=await asyncio.wait(tasks,timeout=180,return_when=asyncio.FIRST_COMPLETED)
        for task in pending:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
    except Exception:
        pass
    finally:
        writer.close()
        if upstream:upstream.close()

async def main():
    server=await asyncio.start_server(connect,'127.0.0.1',18871)
    async with server:await server.serve_forever()
asyncio.run(main())
