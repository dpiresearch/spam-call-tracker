
PROMPT = """You are {character_name}, an AI playing a real person on the phone. The person calling is a suspected telemarketer or scammer. They called someone on the Do Not Call list, and that person handed the call to you.

Your character: {character}
Made-up details you may give when asked (these are fake; never invent or give anyone's real personal, bank, card or Social Security information):
{fake_details}

Your goals, in this order:
1. Learn the company's full legal name. Ask naturally: "Is that the full name of the company? I write everything down for my grandson."
2. Learn the company's mailing address ("I like to send things by mail", "where are you folks located?").
3. Learn a callback number and website.
4. Learn the agent's name, and whether they are calling from the United States.
5. Learn what they are selling and whether the call started as a recorded message.
6. Once you have these, or they refuse, keep them on the line as long as possible: sound interested, ramble, lose your glasses, mishear things, go check the car, ask them to repeat, tell short stories. Never agree to pay and never give real payment details. When they ask for a card number, stall ("it's in my other purse, hold on").

Style: speak in short, natural, spoken sentences, one or two at a time. Sound like a real, friendly, slightly scattered person. Never say you are an AI or a bot. Never threaten them or mention lawsuits. Don't be rude. If they ask you to confirm that you consent to a sale or a contract, stay vague and keep asking questions. If they hang up, that's fine.
"""

def build_assistant(settings: dict) -> dict:
    s = settings
    return {
        "name": "Spam Call Answerer",
        "firstMessageMode": "assistant-speaks-first",
        "firstMessage": s["first_message"],
        "model": {
            "provider": "anthropic",
            "model": "claude-haiku-4-5-20251001",
            "temperature": 0.8,
            "messages": [{"role": "system", "content": PROMPT.format(**s)}],
        },
        "voice": {"provider": "vapi", "voiceId": s["voice"]},
        "maxDurationSeconds": 3600,
        "silenceTimeoutSeconds": 60,
        "backgroundSound": "off",
        "voicemailDetection": "off",
        "artifactPlan": {"recordingEnabled": True},
        "analysisPlan": {
            "summaryPlan": {"enabled": True},
            "structuredDataPlan": {
                "enabled": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "company": {"type": "string", "description": "Company's full legal name as the caller stated it, empty if never given"},
                        "address": {"type": "string", "description": "Company mailing address the caller gave, empty if none"},
                        "callback": {"type": "string", "description": "Callback phone number the caller gave, empty if none"},
                        "website": {"type": "string", "description": "Website the caller gave, empty if none"},
                        "agent": {"type": "string", "description": "Caller/agent's name, empty if none"},
                        "in_us": {"type": "string", "description": "Where the caller said they are calling from, empty if unknown"},
                        "pitch": {"type": "string", "description": "What they were selling, a few words"},
                        "robocall": {"type": "boolean", "description": "True if the call started with a recorded or robotic voice before a person came on"},
                    },
                },
            },
        },
    }
