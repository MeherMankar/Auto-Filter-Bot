import asyncio
import aiohttp
import traceback
from info import *
from logging_helper import LOGGER


async def ping_server():
    sleep_time = PING_INTERVAL
    while True:
        await asyncio.sleep(sleep_time)
        try:
            # Skip ping if PING_INTERVAL is 0 or URL is not properly set
            if PING_INTERVAL == 0 or not URL or URL.startswith('https://https'):
                continue
                
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10)
            ) as session:
                async with session.get(URL) as resp:
                    LOGGER.info("Pinged server with response: {}".format(resp.status))
        except TimeoutError:
            LOGGER.error("Couldn't connect to the site URL..!")
        except Exception as e:
            LOGGER.error(f"❌ Exception During Ping: {str(e)}")
