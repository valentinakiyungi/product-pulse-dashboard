from graph import app

state = {"project_name": "MedOps-AI", "status": "", "report_content": ""}
result = app.invoke(state)

with open("status_report.md", "w") as f:
    f.write(result['report_content'])

print(f"\nReport generated: {result['report_content']}")
