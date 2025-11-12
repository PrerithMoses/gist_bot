import requests
import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("DISCORD_TOKEN") 
APPLICATION_ID = 1437313594478825502
GUILD_ID = 1437315225291456647

url = f"https://discord.com/api/v10/applications/{1437313594478825502}/guilds/{1437315225291456647}/commands"

commands = [
    {
        "name": "about",
        "description": "Show bot information"
    },
    {
        "name": "explain",
        "description": "Explain a CSA concept",
        "options": [
            {
                "name": "concept",
                "description": "CSA concept name",
                "type": 3,
                "required": True
            }
        ]
    },
    {
        "name": "summarize",
        "description": "Summarize a research paper",
        "options": [
            {
                "name": "paper_url_or_arxiv",
                "description": "Paper URL or arXiv ID",
                "type": 3,
                "required": True
            },
            {
                "name": "max_words",
                "description": "Maximum summary length",
                "type": 4,
                "required": False
            }
        ]
    }
]

headers = {
    "Authorization": f"Bot {BOT_TOKEN}",
    "Content-Type": "application/json"
}

for command in commands:
    response = requests.post(url, headers=headers, json=command)
    if response.status_code == 201:
        print(f"✅ Registered command: {command['name']}")
    else:
        print(f"❌ Failed to register {command['name']}: {response.status_code} - {response.text}")
