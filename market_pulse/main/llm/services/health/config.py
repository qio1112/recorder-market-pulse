from main.llm.runtime.contracts import Settings

CONFIG = Settings(
    key="health",
    mode="probe",
    deadline=9.6,
    max_tokens=512,
    turns=1,
    repairs=0,
)
