"""
Elon Agent - Host Coordinator for Badminton Scheduling
Uses LangGraph with Groq for A2A multi-agent coordination
"""

import asyncio
import uuid
import httpx
from dotenv import load_dotenv
from langgraph.prebuilt import create_react_agent
from langchain_groq import ChatGroq
from langchain_core.tools import tool

from a2a.client import A2ACardResolver, A2AClient
from a2a.types import (
    AgentCard,
    MessageSendParams,
    SendMessageRequest,
)
import datetime
import os


load_dotenv()


# In-memory database for court schedules
COURT_SCHEDULE = {
    "2025-11-10": {"08:00": "available", "09:00": "available", "10:00": "available"},
    "2025-11-11": {"08:00": "available", "09:00": "available", "10:00": "busy", "11:00": "available"},
    "2025-11-12": {"08:00": "available", "09:00": "available", "10:00": "available"},
    "2025-11-14": {"08:00": "available", "09:00": "available", "10:00": "available"},
    "2025-11-15": {"08:00": "available", "09:00": "available", "10:00": "available"},
}


@tool
def list_court_availabilities(date: str) -> dict:
    """
    List available and booked time slots for a given date.
    Use this to check what court slots are available for booking.
    
    Args:
        date: The date to check in format YYYY-MM-DD (e.g., "2025-11-14")
    """
    if date not in COURT_SCHEDULE:
        return {
            "status": "error",
            "message": f"No schedule found for {date}. Available dates: {list(COURT_SCHEDULE.keys())}",
        }

    daily_schedule = COURT_SCHEDULE[date]
    available_slots = [t for t, v in daily_schedule.items() if v == "available"]
    booked_slots = {t: v for t, v in daily_schedule.items() if v != "available"}

    return {
        "status": "success",
        "message": f"Schedule for {date}.",
        "available_slots": available_slots,
        "booked_slots": booked_slots,
    }


@tool
def book_badminton_court(date: str, start_time: str, reservation_name: str) -> dict:
    """
    Book a badminton court for a specific date and time.
    
    Args:
        date: The date to book in format YYYY-MM-DD
        start_time: The time slot to book (e.g., "09:00")
        reservation_name: Name for the reservation
    """
    if date not in COURT_SCHEDULE:
        return {"status": "error", "message": f"No schedule for {date}."}

    if start_time not in COURT_SCHEDULE[date]:
        return {"status": "error", "message": f"Invalid time. Available times: {list(COURT_SCHEDULE[date].keys())}"}

    if COURT_SCHEDULE[date][start_time] != "available":
        return {
            "status": "error",
            "message": f"Slot {start_time} on {date} already booked by {COURT_SCHEDULE[date][start_time]}.",
        }

    COURT_SCHEDULE[date][start_time] = reservation_name

    return {
        "status": "success",
        "message": f"Successfully booked {date} at {start_time} for {reservation_name}!",
    }


class RemoteAgentConnections:
    """Manages connections to remote A2A agents."""
    
    def __init__(self):
        self.connections = {}
        self.cards = {}
        self.http_client = httpx.AsyncClient(timeout=30)
    
    async def load_agents(self, urls: list):
        """Load agent cards from remote URLs."""
        for url in urls:
            try:
                resolver = A2ACardResolver(self.http_client, url)
                card = await resolver.get_agent_card()
                self.connections[card.name] = A2AClient(self.http_client, card, url=url)
                self.cards[card.name] = card
                print(f"✅ Connected to: {card.name}")
            except Exception as e:
                print(f"⚠️ Failed to connect to {url}: {e}")
    
    async def send_message(self, agent_name: str, message: str) -> str:
        """Send a message to a remote agent."""
        if agent_name not in self.connections:
            return f"Error: No agent named '{agent_name}' found. Available agents: {list(self.connections.keys())}"
        
        client = self.connections[agent_name]
        message_id = str(uuid.uuid4())
        
        payload = {
            "message": {
                "role": "user",
                "parts": [{"type": "text", "text": message}],
                "messageId": message_id,
            }
        }
        
        try:
            request = SendMessageRequest(id=message_id, params=MessageSendParams.model_validate(payload))
            response = await client.send_message(request)
            
            # Extract text from response
            if response.result and response.result.status:
                if response.result.status.message:
                    parts = response.result.status.message.parts
                    if parts:
                        for part in parts:
                            if hasattr(part, 'root') and hasattr(part.root, 'text'):
                                return part.root.text
                            elif hasattr(part, 'text'):
                                return part.text
            return str(response)
        except Exception as e:
            return f"Error communicating with {agent_name}: {str(e)}"


# Global connection manager
remote_agents = RemoteAgentConnections()


def create_send_message_tool():
    """Create the send_message tool with access to remote agents."""
    
    @tool
    def send_message_to_agent(agent_name: str, message: str) -> str:
        """
        Send a message to a friend agent to ask about their availability or other scheduling questions.
        
        Args:
            agent_name: The name of the agent to send the message to (e.g., "Jeff's Agent" or "Mark's Agent")
            message: The message to send to the agent
        """
        # Use synchronous httpx to avoid asyncio issues
        import httpx
        import json
        import time
        
        # Map agent names to URLs
        agent_urls = {
            "Jeff's Agent": "http://localhost:10004",
            "Mark's Agent": "http://localhost:10005",
        }
        
        url = agent_urls.get(agent_name)
        if not url:
            return f"Error: Unknown agent '{agent_name}'. Available agents: {list(agent_urls.keys())}"
        
        message_id = str(uuid.uuid4())
        payload = {
            "jsonrpc": "2.0",
            "id": message_id,
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "parts": [{"type": "text", "text": message}],
                    "messageId": message_id,
                }
            }
        }
        
        # Retry logic for rate limits
        max_retries = 3
        for attempt in range(max_retries):
            try:
                # Add delay between agent calls to avoid rate limits
                if attempt > 0:
                    time.sleep(5)  # Wait 5 seconds between retries
                
                with httpx.Client(timeout=120) as client:
                    response = client.post(url, json=payload)
                    response.raise_for_status()
                    data = response.json()
                    
                    # Check for rate limit error in response
                    if "error" in data:
                        error_msg = str(data.get("error", ""))
                        if "rate_limit" in error_msg.lower() or "429" in error_msg:
                            if attempt < max_retries - 1:
                                print(f"Rate limit hit, waiting 5s before retry...")
                                time.sleep(5)
                                continue
                    
                    # Extract the response text
                    if "result" in data and data["result"]:
                        result = data["result"]
                        if "status" in result and result["status"]:
                            status = result["status"]
                            if "message" in status and status["message"]:
                                parts = status["message"].get("parts", [])
                                for part in parts:
                                    if "text" in part:
                                        return part["text"]
                    
                    return f"Response from {agent_name}: {json.dumps(data)}"
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"Error contacting {agent_name}, retrying in 5s: {e}")
                    time.sleep(5)
                    continue
                return f"Error contacting {agent_name}: {str(e)}"
        
        return f"Failed to contact {agent_name} after {max_retries} attempts"
    
    return send_message_to_agent


async def create_elon_agent():
    """Create and return the Elon Agent."""
    
    # Load remote agents
    friend_urls = ["http://localhost:10004", "http://localhost:10005"]
    await remote_agents.load_agents(friend_urls)
    
    # Get friend names for the prompt
    friend_names = list(remote_agents.cards.keys())
    friends_str = "\n".join(f"- {name}" for name in friend_names) if friend_names else "No friends connected yet"
    
    # Create the LLM - using faster 8b model with higher rate limits
    llm = ChatGroq(model="llama-3.1-8b-instant", temperature=0)
    
    # Define tools
    tools = [
        create_send_message_tool(),
        list_court_availabilities,
        book_badminton_court,
    ]
    
    # System prompt
    system_prompt = f"""You are Elon's scheduling assistant - a helpful coordinator who loves Badminton.
Your mission: organize a badminton game with friends.

Your workflow:
1. Ask friends about their availability using the send_message_to_agent tool
2. Find a common time when everyone is free
3. Check court availability using list_court_availabilities
4. Book a court using book_badminton_court

**Your Friends (use these exact names with send_message_to_agent):**
{friends_str}

**Today's Date:** {datetime.datetime.now().strftime('%Y-%m-%d')}

Be friendly and helpful! Always confirm with the user before booking."""
    
    # Create LangGraph ReAct agent
    agent = create_react_agent(llm, tools, prompt=system_prompt)
    
    return agent


# Simple web interface using FastAPI
def create_app():
    from fastapi import FastAPI, Request
    from fastapi.responses import HTMLResponse, JSONResponse
    
    app = FastAPI(title="Elon Agent - Badminton Scheduler")
    
    agent = None
    
    @app.on_event("startup")
    async def startup():
        nonlocal agent
        print("🌟 Starting up the Elon Agent...")
        agent = await create_elon_agent()
        print("✅ Elon Agent is ready to coordinate badminton games!")
    
    @app.get("/", response_class=HTMLResponse)
    async def home():
        return """
        <!DOCTYPE html>
        <html>
        <head>
            <title>Elon Agent - Badminton Scheduler</title>
            <style>
                * { box-sizing: border-box; margin: 0; padding: 0; }
                body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; 
                       background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%); 
                       min-height: 100vh; color: #fff; }
                .container { max-width: 800px; margin: 0 auto; padding: 20px; }
                h1 { text-align: center; margin: 20px 0; font-size: 2em; 
                     background: linear-gradient(90deg, #00d4ff, #7c3aed); 
                     -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
                .subtitle { text-align: center; color: #888; margin-bottom: 30px; }
                #chat { background: rgba(255,255,255,0.05); border-radius: 16px; 
                        padding: 20px; height: 400px; overflow-y: auto; margin-bottom: 20px;
                        border: 1px solid rgba(255,255,255,0.1); }
                .message { margin: 10px 0; padding: 12px 16px; border-radius: 12px; max-width: 80%; }
                .user { background: linear-gradient(135deg, #7c3aed, #6366f1); margin-left: auto; }
                .agent { background: rgba(255,255,255,0.1); }
                .input-container { display: flex; gap: 10px; }
                #input { flex: 1; padding: 16px; border-radius: 12px; border: none; 
                         background: rgba(255,255,255,0.1); color: #fff; font-size: 16px; }
                #input::placeholder { color: #888; }
                #input:focus { outline: 2px solid #7c3aed; }
                button { padding: 16px 32px; border-radius: 12px; border: none; 
                         background: linear-gradient(135deg, #00d4ff, #7c3aed); 
                         color: #fff; font-weight: bold; cursor: pointer; transition: transform 0.2s; }
                button:hover { transform: scale(1.05); }
                button:disabled { opacity: 0.5; cursor: not-allowed; }
                .loading { color: #888; font-style: italic; }
            </style>
        </head>
        <body>
            <div class="container">
                <h1>🏸 Elon Agent</h1>
                <p class="subtitle">Badminton Scheduling Coordinator (Powered by Groq)</p>
                <div id="chat"></div>
                <div class="input-container">
                    <input type="text" id="input" placeholder="Ask me to organize a badminton game..." 
                           onkeypress="if(event.key==='Enter')send()">
                    <button onclick="send()">Send</button>
                </div>
            </div>
            <script>
                async function send() {
                    const input = document.getElementById('input');
                    const chat = document.getElementById('chat');
                    const message = input.value.trim();
                    if (!message) return;
                    
                    chat.innerHTML += `<div class="message user">${message}</div>`;
                    input.value = '';
                    chat.innerHTML += `<div class="message agent loading" id="loading">Thinking...</div>`;
                    chat.scrollTop = chat.scrollHeight;
                    
                    try {
                        const res = await fetch('/chat', {
                            method: 'POST',
                            headers: {'Content-Type': 'application/json'},
                            body: JSON.stringify({message})
                        });
                        const data = await res.json();
                        document.getElementById('loading').remove();
                        chat.innerHTML += `<div class="message agent">${data.response}</div>`;
                    } catch (e) {
                        document.getElementById('loading').remove();
                        chat.innerHTML += `<div class="message agent">Error: ${e.message}</div>`;
                    }
                    chat.scrollTop = chat.scrollHeight;
                }
            </script>
        </body>
        </html>
        """
    
    @app.post("/chat")
    async def chat(request: Request):
        data = await request.json()
        user_message = data.get("message", "")
        
        try:
            # Invoke the LangGraph agent
            result = await agent.ainvoke({"messages": [("user", user_message)]})
            
            # Extract the final message
            messages = result.get("messages", [])
            if messages:
                last_message = messages[-1]
                if hasattr(last_message, 'content'):
                    response = last_message.content
                else:
                    response = str(last_message)
            else:
                response = "I couldn't process that request."
            
            return JSONResponse({"response": response})
        except Exception as e:
            import traceback
            traceback.print_exc()
            return JSONResponse({"response": f"Error: {str(e)}"})
    
    return app


if __name__ == "__main__":
    import uvicorn
    app = create_app()
    uvicorn.run(app, host="127.0.0.1", port=8000)
