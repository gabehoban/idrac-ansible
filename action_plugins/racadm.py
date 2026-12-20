import re

from ansible.errors import AnsibleActionFail
from ansible.plugins.action import ActionBase


class ActionModule(ActionBase):
    """Converge iDRAC7/8/9 settings over SSH with racadm.

    settings:  attributes, e.g. iDRAC.NIC.DNSRegister: Disabled
    settings9: iDRAC9-only attributes, merged over settings
    """

    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        gen = task_vars.get("idrac_generation") or self._generation()
        result["ansible_facts"] = {"idrac_generation": gen}

        settings = dict(self._task.args.get("settings") or {})
        if gen == 9:
            settings.update(self._task.args.get("settings9") or {})
        groups, changes = {}, {}
        for key, value in settings.items():
            group, name = key.rsplit(".", 1)
            if group not in groups:
                groups[group] = self._read_group(group)
            if name not in groups[group]:
                raise AnsibleActionFail(f"{key} not found in racadm group {group}")
            current, value = groups[group][name], str(value)
            if current != value:
                changes[key] = (current, value)
                if not self._task.check_mode:
                    self._racadm(f'set {key} "{value}"')
                    # A write can change other values (e.g. disabling DHCP DNS clears the DNS servers).
                    groups = {}

        result["changed"] = bool(changes)
        result["diff"] = {
            "before": "".join(f"{k}: {old}\n" for k, (old, _) in changes.items()),
            "after": "".join(f"{k}: {new}\n" for k, (_, new) in changes.items()),
        }
        return result

    def _generation(self):
        out = self._racadm("get iDRAC.Info.Type")
        # Type prints as a label or a code: 12G/13G (iDRAC7/8) are 16-34, 14G and later (iDRAC9) are 48+.
        if re.search(r"\b(1[23]G|1[67]|2[1-9]|3[0-4])\b", out):
            return 7
        if re.search(r"\b(1[4-9]G|4[89]|[5-9]\d)\b", out):
            return 9
        raise AnsibleActionFail(f"unrecognised iDRAC type: {out.strip()}")

    def _read_group(self, group):
        # Lines are name=value, read-only ones prefixed with '#', after a [Key=...] header.
        lines = self._racadm(f"get {group}").splitlines()
        return dict(l.lstrip("# ").split("=", 1) for l in lines if "=" in l and not l.startswith("["))

    def _racadm(self, cmd):
        out = self._low_level_execute_command(f"racadm {cmd}", executable=False)["stdout"]
        # racadm exits 0 on errors
        if re.search(r"ERROR|Invalid", out):
            raise AnsibleActionFail(f"racadm {cmd}: {out.strip()}")
        return out
