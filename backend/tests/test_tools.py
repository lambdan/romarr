def test_failure_reason_names_the_signal():
    from romarr.tools import failure_reason

    progress = "Compressing, 10.0% complete...\rCompressing, 69.5% complete... (ratio=57.7%)"
    assert failure_reason(progress, -9) == (
        "Compressing, 69.5% complete... (ratio=57.7%) (killed by SIGKILL (out of memory?))"
    )
    assert failure_reason("Error: disk full\n", 1) == "Error: disk full (exit code 1)"
    assert failure_reason("", 2) == "exit code 2"


def test_tool_logging_shows_the_command_without_gentle(caplog):
    import logging

    from romarr.tools import gentle, tool_finished, tool_started

    cmd = gentle("/usr/bin/chdman", "createdvd", "-i", "a b.iso")
    with caplog.at_level(logging.INFO, logger="romarr.tools"):
        started = tool_started(cmd)
        tool_finished(cmd, -9, started)
    assert caplog.messages[0] == "Running /usr/bin/chdman createdvd -i 'a b.iso'"
    assert caplog.messages[1].startswith("chdman finished in ")
    assert caplog.messages[1].endswith("(killed by SIGKILL (out of memory?))")


def test_memory_summary():
    import sys

    from romarr import memory

    text = memory.summary()
    if sys.platform == "linux":
        assert text is not None and text.startswith("romarr ")
    else:
        assert text is None
