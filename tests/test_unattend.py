"""The Windows answer file and first-logon script are generated text, so they are easy to break silently."""

import re
import sys
import unittest
import xml.dom.minidom
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from compute import Compute  # noqa: E402

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyForTestsOnly000000000000000"
PASSWORD = "0123456789abcdef0123-Aa1"


class AnswerFileTests(unittest.TestCase):
    def test_every_profile_is_well_formed_xml(self):
        for name, profile in Compute.WINDOWS.items():
            with self.subTest(profile=name):
                text = Compute.unattend("lab-pc", PASSWORD, KEY, profile)
                xml.dom.minidom.parseString(text)

    def test_command_lines_stay_under_the_windows_limit(self):
        # Windows rejects the whole answer file when one CommandLine exceeds 1024 characters.
        for name, profile in Compute.WINDOWS.items():
            text = Compute.unattend("lab-pc", PASSWORD, KEY, profile)
            for command in re.findall(r"<CommandLine>(.*?)</CommandLine>", text, re.S):
                with self.subTest(profile=name):
                    self.assertLess(len(command), 1024)

    def test_uefi_profile_has_efi_and_msr_partitions(self):
        text = Compute.unattend("lab-pc", PASSWORD, KEY, Compute.WINDOWS["windows-11"])
        self.assertIn("<Type>EFI</Type>", text)
        self.assertIn("<Type>MSR</Type>", text)
        self.assertIn("BypassTPMCheck", text)

    def test_bios_profile_has_one_active_partition(self):
        text = Compute.unattend("lab-pc", PASSWORD, KEY, Compute.WINDOWS["windows-server-2025"])
        self.assertNotIn("<Type>EFI</Type>", text)
        self.assertIn("<Active>true</Active>", text)

    def test_language_follows_the_media(self):
        server = Compute.unattend("lab-pc", PASSWORD, KEY, Compute.WINDOWS["windows-server-2025"])
        client = Compute.unattend("lab-pc", PASSWORD, KEY, Compute.WINDOWS["windows-10"])
        self.assertIn("<UILanguage>en-US</UILanguage>", server)
        self.assertIn("<UILanguage>en-GB</UILanguage>", client)

    def test_server_uses_the_administrator_account_and_clients_a_local_admin(self):
        server = Compute.unattend("lab-pc", PASSWORD, KEY, Compute.WINDOWS["windows-server-2025"])
        client = Compute.unattend("lab-pc", PASSWORD, KEY, Compute.WINDOWS["windows-10"])
        self.assertIn("<AdministratorPassword>", server)
        self.assertIn("<Name>admin</Name>", client)

    def test_weak_or_unsafe_passwords_are_rejected(self):
        for bad in ("pass word", "a<b", "x'y", ""):
            with self.subTest(password=bad), self.assertRaises(RuntimeError):
                Compute.unattend("lab-pc", bad, KEY, Compute.WINDOWS["windows-10"])

    def test_computer_name_is_trimmed_to_fifteen_characters(self):
        text = Compute.unattend("a-very-long-instance-name-here", PASSWORD, KEY, Compute.WINDOWS["windows-10"])
        self.assertRegex(text, r"<ComputerName>[A-Za-z0-9-]{1,15}</ComputerName>")


class SetupScriptTests(unittest.TestCase):
    def test_script_installs_ssh_and_writes_the_keys(self):
        script = Compute.setup_script([KEY, KEY.replace("Example", "Another")])
        self.assertIn("administrators_authorized_keys", script)
        self.assertEqual(script.count("ssh-ed25519"), 2)
        self.assertIn("Get-AuthenticodeSignature", script)  # the OpenSSH package signature is checked

    def test_invalid_key_is_rejected(self):
        with self.assertRaises(RuntimeError):
            Compute.setup_script(["ssh-ed25519 AAAA'; Remove-Item C:\\ -Recurse #"])

    def test_domain_join_is_optional(self):
        self.assertNotIn("Add-Computer", Compute.setup_script([KEY]))
        join = {"domain": "lab.local", "netbios": "LAB", "dns": "192.168.122.5", "password": PASSWORD}
        script = Compute.setup_script([KEY], join)
        self.assertIn("Add-Computer -DomainName 'lab.local'", script)
        self.assertIn("192.168.122.5", script)

    def test_domain_join_rejects_injection(self):
        join = {"domain": "lab.local'; calc #", "netbios": "LAB", "dns": "192.168.122.5", "password": PASSWORD}
        with self.assertRaises(RuntimeError):
            Compute.setup_script([KEY], join)


class NetworkXmlTests(unittest.TestCase):
    def setUp(self):
        self.compute = Compute("/tmp/storage", "/tmp/base.qcow2", "/tmp/key.pub")

    def test_isolated_network_has_no_forwarding(self):
        text = self.compute.lab_xml("cyber-lab", 11, False)
        xml.dom.minidom.parseString(text)
        self.assertNotIn("<forward", text)
        self.assertIn("10.77.11.1", text)

    def test_internet_network_uses_nat(self):
        self.assertIn("<forward mode='nat'/>", self.compute.lab_xml("cyber-lab", 11, True))

    def test_redefinition_repeats_the_uuid(self):
        text = self.compute.lab_xml("cyber-lab", 11, False, "0123abcd-0123-4abc-8abc-0123456789ab")
        self.assertIn("<uuid>0123abcd-0123-4abc-8abc-0123456789ab</uuid>", text)


if __name__ == "__main__":
    unittest.main()
