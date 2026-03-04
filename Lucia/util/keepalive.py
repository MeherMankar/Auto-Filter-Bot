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
            # Skip ping if PING_INTERVAL is 0
            if PING_INTERVAL == 0:
                continue
                
            # Debug URL
            LOGGER.info(f"Ping URL: {URL}")
            
            # Skip if URL is malformed
            if not URL or 'https://' not in URL or URL.count('https://') > 1:
                LOGGER.error(f"Malformed URL detected: {URL}")
                continue
                
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10)
            ) as session:
                ping_url = URL if URL.startswith('http') else f"https://{URL}"
                async with session.get(ping_url) as resp:
                    LOGGER.info("Pinged server with response: {}".format(resp.status))
        except TimeoutError:
            LOGGER.error("Couldn't connect to the site URL..!")
        except Exception as e:
            LOGGER.error(f"❌ Exception During Ping: {str(e)}")
