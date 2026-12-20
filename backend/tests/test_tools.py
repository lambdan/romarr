

def test_failure_reason_names_the_signal():
    from romarr.tools import failure_reason

    progress = "Compressing, 10.0% complete...\rCompressing, 69.5% complete... (ratio=57.7%)"
    assert failure_reason(progress, -9) == (
        "Compressing, 69.5% complete... (ratio=57.7%) (killed by SIGKILL (out of memory?))"
    )
    assert failure_reason("Error: disk full\n", 1) == "Error: disk full (exit code 1)"
    assert failure_reason("", 2) == "exit code 2"
