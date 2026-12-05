"""Print ElevenLabs credits left; exit 1 if fewer than the given minimum. Never prints the key."""
import sys
import requests

key = open(".env", encoding="utf-8").read().split("ELEVENLABS_API_KEY=")[1].split()[0]
j = requests.get("https://api.elevenlabs.io/v1/user/subscription", headers={"xi-api-key": key}, timeout=30).json()
left = j["character_limit"] - j["character_count"]
print(f"credits left: {left} of {j['character_limit']}")
sys.exit(0 if left >= (int(sys.argv[1]) if len(sys.argv) > 1 else 0) else 1)
