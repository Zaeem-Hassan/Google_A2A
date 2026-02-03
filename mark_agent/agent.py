from crewai import LLM, Agent, Crew, Process, Task
from dotenv import load_dotenv
import os

load_dotenv()
# Step1: Agent & Tool
from tools import AvailabilityTool

class MarkAgent():

    SUPPORTED_CONTENT_TYPES = ["text", "text/plain"]

    def __init__(self):

        self.api_key = os.getenv("GROQ_API_KEY_2")
        if not self.api_key:
            raise ValueError("GROQ_API_KEY_2 not found in environment")
        
        # Use Groq provider with LiteLLM
        self.llm = LLM(
                model="groq/llama-3.1-8b-instant",
                api_key=self.api_key,
            )

        self.agent = Agent(
                    role="Scheduling Assistant",
                    goal="Answer questions about Mark's availability.",
                    backstory="You are a helpful scheduling assistant who checks Mark's calendar.",
                    tools=[AvailabilityTool()],
                    llm=self.llm,
                )

    async def invoke(self, user_question):
        try:
            task = Task(
                description=f"Answer this question: '{user_question}'",
                expected_output="A clear answer about Mark's availability.",
                agent=self.agent
            )

            crew = Crew(
                    agents=[self.agent],
                    tasks=[task],
                    process=Process.sequential,
                )
            
            result = crew.kickoff()
            return str(result) if result else "No response available"
        except Exception as e:
            print(f"[ERROR] mark_agent.invoke: {e}")
            return f"Sorry, I encountered an error: {str(e)}"
    

#mark_agent = MarkAgent()
#import asyncio
#print(asyncio.run(mark_agent.invoke("Is Mark available on 14th November 2025?")))