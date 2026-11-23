"""Label every ARA playbook run with the strategy Ansible runs it with.

ARA reads its default labels from ARA_DEFAULT_LABELS when its callback loads.
This callback sits in an earlier callback directory, so Ansible loads it first:
it adds strategy:<name> from Ansible's effective configuration, which counts
ANSIBLE_STRATEGY however it was set, including for a single command.
"""

import os

from ansible import constants as C
from ansible.plugins.callback import CallbackBase


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "aggregate"
    CALLBACK_NAME = "ara_strategy_label"
    CALLBACK_NEEDS_ENABLED = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        labels = [
            label
            for label in os.environ.get("ARA_DEFAULT_LABELS", "").split(",")
            if label and not label.startswith("strategy:")
        ]
        labels.append(f"strategy:{C.DEFAULT_STRATEGY}")
        os.environ["ARA_DEFAULT_LABELS"] = ",".join(labels)
