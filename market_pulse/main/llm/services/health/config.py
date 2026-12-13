from main.llm.runtime.contracts import Settings


class HealthSettings(Settings):
    local_timeout: float = 20
    cloud_timeout: float = 25
    # Allow two serial local probes, then return partial results before the registry deadline.
    collection_timeout: float = 45


CONFIG = HealthSettings(
    key="health",
    mode="probe",
    deadline=50,
    max_tokens=512,
    turns=1,
    repairs=0,
)
