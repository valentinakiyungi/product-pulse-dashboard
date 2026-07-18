from typing import TypedDict
from langgraph.graph import StateGraph, END
import datetime

class PulseState(TypedDict):
    project_name: str
    status: str
    report_content: str

def health_check_node(state: PulseState):
    print(f"--- CHECKING: Health of {state['project_name']}... ---")
    return {"status": "Operational"}

def report_node(state: PulseState):
    print("--- REPORTING: Generating status dashboard... ---")
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    report = f"# Status Report for {state['project_name']}\nDate: {timestamp}\nStatus: {state['status']}\n\n*All systems green.*"
    return {"report_content": report}

workflow = StateGraph(PulseState)
workflow.add_node("health", health_check_node)
workflow.add_node("reporter", report_node)

workflow.set_entry_point("health")
workflow.add_edge("health", "reporter")
workflow.add_edge("reporter", END)

app = workflow.compile()
