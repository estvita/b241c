import json
import httpx
import asyncio

async def check_robot():
    try:
        with open("bitrix_app/tokens.json", "r") as f: # Adjust path if needed
            tokens = json.load(f)
    except FileNotFoundError:
        try:
            with open("tokens.json", "r") as f:
                tokens = json.load(f)
        except:
            print("tokens.json not found. App not installed yet.")
            return

    domain = tokens.get("domain", "bitrix24.com")
    if not domain.startswith("http"):
        domain = f"https://{domain}"
        
    url = f"{domain}/rest/bizproc.activity.list"
    params = {"auth": tokens["access_token"]}

    print(f"Checking robot at: {url}")

    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(url, json=params, timeout=10.0)
            
            if response.status_code == 200:
                data = response.json()
                if "result" in data:
                    activities = data["result"]
                    print(f"\nFound {len(activities)} registered activities:")
                    found_target = False
                    for act in activities:
                        # Assuming act is either a dict or just the code
                        if isinstance(act, dict):
                            code = act.get('CODE')
                            name = act.get('NAME')
                            print(f"- Code: {code}, Name: {name}")
                        else:
                            code = act
                            print(f"- Code: {code}")

                        if code == '1c_sender_robot':
                            found_target = True
                    
                    if found_target:
                        print("\nSUCCESS: Robot '1c_sender_robot' is registered!")
                    else:
                        print("\nWARNING: Robot '1c_sender_robot' NOT found in the list.")
                else:
                    print(f"Error in response: {data}")
            elif response.status_code == 401:
                 print("Error: 401 Unauthorized. Access token might be expired.")
            else:
                print(f"Error: HTTP {response.status_code}")
                print(response.text)
        except Exception as e:
            print(f"Request failed: {e}")

if __name__ == "__main__":
    asyncio.run(check_robot())
