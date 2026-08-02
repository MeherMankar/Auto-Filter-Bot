import re
import os
from os import environ, getenv
from Script import script

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

id_pattern = re.compile(r'^.\d+$')

def is_enabled(value, default):
    if value.lower() in ["true", "yes", "1", "enable", "y"]:
        return True
    elif value.lower() in ["false", "no", "0", "disable", "n"]:
        return False
    else:
        return default


# Required environment variables check
required_vars = ['API_ID', 'API_HASH', 'BOT_TOKEN', 'DATABASE_URI', 'ADMINS', 'CHANNELS', 'LOG_CHANNEL', 'BIN_CHANNEL']
missing_vars = [var for var in required_vars if not environ.get(var)]
if missing_vars:
    print(f"❌ Missing required environment variables: {', '.join(missing_vars)}")
    print("Please check your .env file and fill in all required values.")
    exit(1)

SESSION = environ.get('SESSION', 'media_search')
API_ID = int(environ.get('API_ID'))
API_HASH = environ.get('API_HASH')
BOT_TOKEN = environ.get('BOT_TOKEN')

# ── IMDB / TMDB API keys ──────────────────────────────────────────────────────
OMDB_API_KEY  = environ.get('OMDB_API_KEY', '')
TMDB_API_KEY  = environ.get('TMDB_API_KEY', '')

CACHE_TIME = int(environ.get('CACHE_TIME', 300))
USE_CAPTION_FILTER = bool(environ.get('USE_CAPTION_FILTER', True))

PICS = (environ.get('PICS')).split() 
NOR_IMG = environ.get("NOR_IMG")
MELCOW_VID = environ.get("MELCOW_VID")
SPELL_IMG = environ.get("SPELL_IMG")
SUBSCRIPTION = environ.get('SUBSCRIPTION')
FSUB_IMG = (environ.get('FSUB_IMG')).split() 

ADMINS = [int(admin) if id_pattern.search(admin) else admin for admin in environ.get('ADMINS').split()] 
CHANNELS = [int(ch) if id_pattern.search(ch) else ch for ch in environ.get('CHANNELS').split()]
LOG_CHANNEL = int(environ.get('LOG_CHANNEL'))  
BIN_CHANNEL = int(environ.get('BIN_CHANNEL'))  
MOVIE_UPDATE_CHANNEL = int(environ.get('MOVIE_UPDATE_CHANNEL'))  
PREMIUM_LOGS = int(environ.get('PREMIUM_LOGS')) 
auth_grp = environ.get('AUTH_GROUP')
AUTH_GROUPS = [int(ch) for ch in auth_grp.split()] if auth_grp else None
reqst_channel = environ.get('REQST_CHANNEL_ID') 
REQST_CHANNEL = int(reqst_channel) if reqst_channel and id_pattern.search(reqst_channel) else None
support_chat_id = environ.get('SUPPORT_CHAT_ID') 
SUPPORT_CHAT_ID = int(support_chat_id) if support_chat_id and id_pattern.search(support_chat_id) else None

DATABASE_URI = environ.get('DATABASE_URI')
DATABASE_NAME = environ.get('DATABASE_NAME', 'Cluster0')
COLLECTION_NAME = environ.get('COLLECTION_NAME', 'SilentXBotz_files')

MULTIPLE_DB = is_enabled(os.environ.get('MULTIPLE_DB', 'True'), True)
DATABASE_URI2 = environ.get('DATABASE_URI2')
DB_CHANGE_LIMIT = int(environ.get('DB_CHANGE_LIMIT', '432')) 

GRP_LNK = environ.get('GRP_LNK')
CHNL_LNK = environ.get('CHNL_LNK')
OWNER_LNK = environ.get('OWNER_LNK')
UPDATE_CHANNEL_LNK = environ.get('UPDATE_CHANNEL_LNK')

AUTH_CHANNEL = environ.get("AUTH_CHANNEL")
AUTH_REQ_CHANNEL = environ.get('AUTH_REQ_CHANNEL')

IS_VERIFY = is_enabled(environ.get('IS_VERIFY', 'False'), False)
LOG_VR_CHANNEL = int(environ.get('LOG_VR_CHANNEL')) if environ.get('LOG_VR_CHANNEL') else None
LOG_API_CHANNEL = int(environ.get('LOG_API_CHANNEL')) if environ.get('LOG_API_CHANNEL') else None
VERIFY_IMG = environ.get("VERIFY_IMG")

TUTORIAL = environ.get("TUTORIAL")
TUTORIAL_2 = environ.get("TUTORIAL_2")
TUTORIAL_3 = environ.get("TUTORIAL_3")

SHORTENER_API = environ.get("SHORTENER_API")
SHORTENER_WEBSITE = environ.get("SHORTENER_WEBSITE")

SHORTENER_API2 = environ.get("SHORTENER_API2")
SHORTENER_WEBSITE2 = environ.get("SHORTENER_WEBSITE2")

SHORTENER_API3 = environ.get("SHORTENER_API3")
SHORTENER_WEBSITE3 = environ.get("SHORTENER_WEBSITE3")

TWO_VERIFY_GAP = int(environ.get('TWO_VERIFY_GAP', '1200'))
THREE_VERIFY_GAP = int(environ.get('THREE_VERIFY_GAP', '54000'))

MOVIE_UPDATE_NOTIFICATION = is_enabled(environ.get("MOVIE_UPDATE_NOTIFICATION", 'False'), False)
NO_RESULTS_MSG = is_enabled(environ.get("NO_RESULTS_MSG", 'True'), True)
MAX_B_TN = environ.get("MAX_B_TN", '8')
MAX_BTN = is_enabled(environ.get('MAX_BTN', 'True'), True)
PORT = environ.get("PORT", '8000')
MSG_ALRT = environ.get('MSG_ALRT', 'Share & Support Us ♥️')
SUPPORT_CHAT = environ.get('SUPPORT_CHAT') 
P_TTI_SHOW_OFF = is_enabled(environ.get('P_TTI_SHOW_OFF', 'False'), False)
IMDB = is_enabled(environ.get('IMDB', 'False'), False)
AUTO_FFILTER = is_enabled(environ.get('AUTO_FFILTER', 'True'), True)
AUTO_DELETE = is_enabled(environ.get('AUTO_DELETE', 'True'), True)
AUTO_DELETE_TIME = int(environ.get("AUTO_DELETE_TIME", '300'))  
BUTTON_MODE = is_enabled(environ.get('BUTTON_MODE', 'True'), True)
IS_LANDSCAPE_POSTER = is_enabled(environ.get('IS_LANDSCAPE_POSTER', 'True'), True)
CUSTOM_FILE_CAPTION = environ.get("CUSTOM_FILE_CAPTION", f"{script.CAPTION}")
BATCH_FILE_CAPTION = environ.get("BATCH_FILE_CAPTION", CUSTOM_FILE_CAPTION)
IMDB_TEMPLATE = environ.get("IMDB_TEMPLATE", f"{script.IMDB_TEMPLATE_TXT}")
LONG_IMDB_DESCRIPTION = is_enabled(environ.get("LONG_IMDB_DESCRIPTION", 'False'), False)
SPELL_CHECK_REPLY = is_enabled(environ.get("SPELL_CHECK_REPLY", 'True'), True)
MAX_LIST_ELM = int(environ.get("MAX_LIST_ELM", '10'))
INDEX_REQ_CHANNEL = int(environ.get('INDEX_REQ_CHANNEL')) if environ.get('INDEX_REQ_CHANNEL') else LOG_CHANNEL
FILE_STORE_CHANNEL = [int(ch) for ch in (environ.get('FILE_STORE_CHANNEL', '')).split()] if environ.get('FILE_STORE_CHANNEL') else []
MELCOW_NEW_USERS = is_enabled(environ.get('MELCOW_NEW_USERS', 'False'), False)
PROTECT_CONTENT = is_enabled(environ.get('PROTECT_CONTENT', 'True'), True)
PM_SEARCH = is_enabled(environ.get('PM_SEARCH', 'True'), True)
EMOJI_MODE = is_enabled(environ.get('EMOJI_MODE', 'False'), False)
PAID_STREAM = is_enabled(environ.get('PAID_STREAM', 'True'), True)
STREAM_MODE = is_enabled(environ.get('STREAM_MODE', 'True'), True)
MAINTENANCE_MODE = is_enabled(environ.get('MAINTENANCE_MODE', 'False'), False) 

IGNORE_WORDS = (list(os.environ.get("IGNORE_WORDS").split(",")) if os.environ.get("IGNORE_WORDS") else [
    "movies", "movie", "episode", "episodes", "south indian", "south indian movie",
    "south movie", "south indian", "web-series", "web series", "webseries", "hindi me bhejo",
    "ful", ",", "!", "kro", "jaldi", "audio", "language", "mkv", "mp4", "web", "series",
    "hollywood", "all", "bollywood", "south", "hd", "karo", "upload", "bhejo",
    "fullepisode", "please", "plz", "send", "link", "dabbed", "dubbed", "season",
])

BAD_WORDS = (list(os.environ.get("BAD_WORDS").split(",")) if os.environ.get("BAD_WORDS") else [
    "Hdhub4u", "cinevood", "skymoviedHD", "skymovieshd", "filmyzilla", "filmywap", 
    "filmyhit", "moviesda", "tamilyogi", "isaimini", "tamilrockers", "tamilblasters",
    "mkvmoviespoint", "mkvcinemas", "bolly4u", "9xmovies", "worldfree4u", "khatrimaza",
    "pagalworld", "pagalmovies", "jio rockers", "teluguwap", "moviezwap", "dvdvilla",
    "ssr movies", "vegamovies", "moviesflix", "hdmovieshub", "hdhub4u", "hdpopcorns",
    "moviescounter", "coolmoviez", "fzmovies", "netnaija", "wawacity", "zone-telechargement",
    "rarbg", "tigole", "qxit", "pxhd", "psa", "joy", "utr", "dtone", "mzabi", "chd",
    "hon3y", "sparks", "shaanig", "daddy", "mkvcage", "yify", "yts", "ettv", "eztv",
    "torrenting", "galaxyrg", "galaxtyy", "cpg", "propers", "remux", "webrip", "hdtv",
    "official", "original", "dubbed", "dual audio", "multi audio", "hq", "hdrip",
    "predvd", "dvdscr", "hdts", "camrip", "hdcam", "hdrip", "brrip", "bdrip",
])

LANGUAGES = ["malayalam", "", "tamil", "", "english", "", "hindi", "", "telugu", "", "kannada", "", "gujarati", "", "marathi", "", "punjabi", ""]
QUALITIES = ["360P", "", "480P", "", "720P", "", "1080P", "", "1440P", "", "2160P", ""]
SEASONS = ["Season 1", "Season 2", "Season 3", "Season 4", "Season 5", "Season 6", "Season 7", "Season 8", "Season 9", "Season 10"]


NO_PORT = bool(environ.get('NO_PORT', False))
APP_NAME = None
if 'DYNO' in environ:
    ON_HEROKU = True
    APP_NAME = environ.get('APP_NAME')
else:
    ON_HEROKU = False
BIND_ADRESS = str(getenv('WEB_SERVER_BIND_ADDRESS', '0.0.0.0'))
FQDN = str(getenv('FQDN', BIND_ADRESS)) if not ON_HEROKU or getenv('FQDN') else APP_NAME+'.herokuapp.com'
URL = "https://{}/".format(FQDN) if ON_HEROKU or NO_PORT else "http://{}:{}/".format(FQDN, PORT)
SLEEP_THRESHOLD = int(environ.get('SLEEP_THRESHOLD', '60'))
WORKERS = int(environ.get('WORKERS', '4'))
SESSION_NAME = str(environ.get('SESSION_NAME', 'SilentXBotz'))
MULTI_CLIENT = False
name = str(environ.get('name', 'SilentX'))
PING_INTERVAL = int(environ.get("PING_INTERVAL", '1200'))
if 'DYNO' in environ:
    ON_HEROKU = True
    APP_NAME = str(getenv('APP_NAME'))
else:
    ON_HEROKU = False
HAS_SSL = bool(getenv('HAS_SSL', False))
# URL construction for Koyeb
if getenv('FQDN'):
    URL = f"https://{getenv('FQDN')}"
else:
    URL = f"http://{BIND_ADRESS}:{PORT}"


REACTIONS = ["🤝", "😇", "🤗", "😍", "👍", "🎅", "😐", "🥰", "🤩", "😱", "🤣", "😘", "👏", "😛", "😈", "🎉", "⚡️", "🫡", "🤓", "😎", "🏆", "🔥", "🤭", "🌚", "🆒", "👻", "😁"]

STAR_PREMIUM_PLANS = {
    1: "7day",
    30: "15day",    
    60: "1month", 
    120: "2month",   
}

Bot_cmds = {
    "start": "ꜱᴛᴀʀᴛ ᴛʜᴇ ʙᴏᴛ",
    "browse": "ʙʀᴏᴡꜱᴇ ᴍᴏᴠɪᴇꜱ ʙʏ ᴄᴀᴛᴇɢᴏʀʏ / ᴛᴀɢ / ɢᴇɴʀᴇ",
    "index": "ʙᴀᴛᴄʜ ɪɴᴅᴇx ᴀ ᴄʜᴀɴɴᴇʟ & ᴇᴀʀɴ ᴄʀᴇᴅɪᴛꜱ",
    "credits": "ᴄʜᴇᴄᴋ ʏᴏᴜʀ ᴍᴏᴠɪᴇ ᴄʀᴇᴅɪᴛꜱ",
    "refer": "ɢᴇᴛ ʀᴇꜰᴇʀʀᴀʟ ʟɪɴᴋ ꜰᴏʀ ᴄʀᴇᴅɪᴛꜱ",
    "genre": "ʙʀᴏᴡꜱᴇ ʙʏ ɢᴇɴʀᴇ",
    "director": "ꜱᴇᴀʀᴄʜ ʙʏ ᴅɪʀᴇᴄᴛᴏʀ",
    "actor": "ꜱᴇᴀʀᴄʜ ʙʏ ᴀᴄᴛᴏʀ",
    "tag": "ʙʀᴏᴡꜱᴇ ʙʏ ᴛᴀɢ",
    "trendlist": "ɢᴇᴛ ᴛᴏᴘ ꜱᴇᴀʀᴄʜ ʟɪꜱᴛ",
    "myplan" : "ᴄʜᴇᴄᴋ ᴘʀᴇᴍɪᴜᴍ ꜱᴜʙꜱᴄʀɪᴘᴛɪᴏɴ",
    "plan" :"ᴄʜᴇᴄᴋ ᴘʀᴇᴍɪᴜᴍ ᴘʀɪᴄᴇ",
    "settings": "ᴄʜᴀɴɢᴇ sᴇᴛᴛɪɴɢs",
    "group_cmd": "ɢʀᴏᴜᴘ ᴄᴏᴍᴍᴀɴᴅꜱ",
    "admin_cmd": "ᴀᴅᴍɪɴ ᴄᴏᴍᴍᴀɴᴅꜱ",
    "details": "ꜱᴇᴇ ɢʀᴏᴜᴘ ꜱᴇᴛᴛɪɴɢꜱ",
    "reset_group": "ʀᴇꜱᴇᴛ ɢʀᴏᴜᴘ ꜱᴇᴛᴛɪɴɢꜱ",
    "stats": "ᴄʜᴇᴄᴋ ʙᴏᴛ ꜱᴛᴀᴛᴜꜱ.",
    "delete": "ᴅᴇʟᴇᴛᴇ ᴀ ꜱᴘᴇᴄɪꜰɪᴄ ꜰɪʟᴇ ꜰʀᴏᴍ ᴅʙ.",
    "movie_update": "ᴏɴ ᴏғғ ᴀᴄᴄᴏʀᴅɪɴɢ ʏᴏᴜʀ ɴᴇᴇᴅᴇᴅ...",
    "pm_search": "ᴘᴍ sᴇᴀʀᴄʜ ᴏɴ ᴏғғ ᴀᴄᴄᴏʀᴅɪɴɢ ʏᴏᴜʀ ɴᴇᴇᴅᴇᴅ...",
    "restart": "ʀᴇꜱᴛᴀʀᴛ ᴛʜᴇ ʙᴏᴛ."
}

#Don't Change Anything Here

if MULTIPLE_DB == False:
    DATABASE_URI = DATABASE_URI
    DATABASE_URI2 = DATABASE_URI
else:
    DATABASE_URI = DATABASE_URI
    DATABASE_URI2 = DATABASE_URI2

AUTH_CHANNEL = [int(ch) for ch in AUTH_CHANNEL.strip().split()] if AUTH_CHANNEL else []
AUTH_REQ_CHANNEL = [int(ch) for ch in AUTH_REQ_CHANNEL.strip().split()] if AUTH_REQ_CHANNEL else []
