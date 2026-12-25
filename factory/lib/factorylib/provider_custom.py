"""Any other agent, run by the `command` in its config.json entry.

Its answer is the file it wrote at `{last_message}`, or else what it printed."""

from factorylib.agentcli import CliAgent


class Custom(CliAgent):
    pass
