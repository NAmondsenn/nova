# Security

**Which version is looked after.** The newest release only. A fault is mended in the next release, which Update Nova brings.

**How to report a fault.** On [Nova's page on GitHub](https://github.com/NAmondsenn/nova), open the Security tab and press "Report a vulnerability". Only you and the author can read what you send there, so please do not open a public issue for it. Say which version you have and how to see the fault, and leave out your own keys, passwords and addresses.

**What to expect.** Nova is one person's project. Reports are read and answered as well as one person can, with no promise of how soon.

**What is meant to be so**, and is not a fault:

- Tailscale is trusted to say who you are. Anyone signed in to your tailnet with a login you listed can use the settings page, and nothing but Tailscale encrypts what passes between a satellite and its brain.
- A satellite trusts its brain with everything its own user can do, because the brain sends it its code. A phone is the exception: you install its app yourself.
- Nothing but the phone's app is signed: not a release, not an update, not the PC's or the Mac's app. An update is trusted because it comes from the repository the brain was cloned from.

[Privacy](docs/privacy.md#what-each-machine-trusts) has the whole of what each machine trusts, and [what can reach Nova](docs/privacy.md#what-can-reach-nova). A way round what that page says is a fault: please report it.
