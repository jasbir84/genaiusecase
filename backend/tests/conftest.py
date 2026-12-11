from hypothesis import HealthCheck, settings

# Property tests need at least 100 examples (tasks.md). Make that the project default.
settings.register_profile(
    "default", max_examples=100, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile("default")
