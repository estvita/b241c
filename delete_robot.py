import json
import httpx
import asyncio

async def delete_robot():
    # Load tokens
    try:
        with open("bitrix_app/tokens.json", "r") as f:
            tokens = json.load(f)
    except FileNotFoundError:
        try:
            with open("tokens.json", "r") as f:
                tokens = json.load(f)
        except:
            print("tokens.json not found. Cannot authenticate.")
            return

    domain = tokens.get("domain", "bitrix24.com")
    if not domain.startswith("http"):
        domain = f"https://{domain}"
        
    url = f"{domain}/rest/bizproc.activity.delete"
    
    # Payload for deletion
    params = {
        "auth": tokens["access_token"],
        "code": "1c_sender_robot" 
    }

    print(f"Attempting to delete robot '1c_sender_robot' at: {url}")

    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(url, json=params)
            
            if response.status_code == 200:
                data = response.json()
                if "error" in data:
                    print(f"Error: {data['error_description']}")
                elif data.get("result") is True:
                    print("SUCCESS: Robot deleted successfully.")
                else:
                    print(f"Unexpected response: {data}")
            elif response.status_code == 401:
                 print("Error: 401 Unauthorized. Access token might be expired.")
            else:
                print(f"Error: HTTP {response.status_code}")
                print(response.text)
        except Exception as e:
            print(f"Request failed: {e}")

if __name__ == "__main__":
    asyncio.run(delete_robot())
