# Tailscale, before you start

This page gets Tailscale ready for Nova: on every machine, signed in to one account, and set the way Nova needs it.

[Tailscale](https://tailscale.com/kb/1151/what-is-tailscale) joins your own devices into one private network, called a tailnet, wherever each of them is. A machine on your tailnet can reach another by its name, and nothing outside the tailnet can reach either. Nova uses it for everything that crosses between machines: a satellite talking to the brain, and your phone or laptop opening the settings page.

## Before you start

- A Tailscale account. You sign in with a login you already have, and that login is the one the settings page will let in.
- The machines you are going to use: the brain, each Raspberry Pi, PC, Mac or Android phone that will run Nova, and the phone or laptop you will open the settings page from.

Tailscale's own pages have the clicks for each step below, and they are linked from each. Its admin console is the website where you look after your tailnet.

## Steps

1. **Install Tailscale on every machine and sign each in to the same account.** [Tailscale's download page](https://tailscale.com/download) has the app or the line for each kind of machine. On the brain and on a Pi the install ends in a terminal: run `tailscale up` as root (`sudo tailscale up` on a Pi), open the link it prints, and sign in. If Tailscale's install line stops because `curl` is not found, which a new Debian machine may not have, run `apt install -y curl` as root and run the line again.
2. **Put it on your phone or laptop too.** The settings page opens only on a device that is on your tailnet, and Nova's app for Android reaches Nova only there. Install the Tailscale app there and sign in to the same account.
3. **Check the brain's name.** On the brain, run `tailscale status`: it lists every machine on your tailnet by name, this one included. Every satellite's set-up offers `nova:10400` as the brain's address, so a brain called `nova` needs nothing more. If yours has another name, either rename the machine in the admin console ([Tailscale's page on machine names](https://tailscale.com/kb/1098/machine-names)), or give its real name, followed by `:10400`, when a satellite's set-up asks for the brain's address.
4. **Switch on MagicDNS and HTTPS certificates** for your tailnet, in the admin console's DNS settings ([Tailscale's page on HTTPS](https://tailscale.com/kb/1153/enabling-https)). MagicDNS is what lets one machine reach another by name. HTTPS certificates give the brain a certificate for its full name, such as `nova.example.ts.net`. The settings page needs both: it is served over HTTPS at that name, and its passkeys work only at an https address. A certificate's name goes in a public list that anyone can search, so give the brain a name you would not mind a stranger reading.
5. **Switch key expiry off for the brain and for each Pi**, in the admin console's list of machines ([Tailscale's page on key expiry](https://tailscale.com/kb/1028/key-expiry)). Tailscale signs a machine out when its key expires, 180 days after it signed in unless you have changed that. A brain that has been signed out can be reached by nothing, and a Pi that has been signed out cannot reach the brain. Signing in again with `tailscale up` mends it. A PC, a Mac and a phone can be left to expire: you are there to sign them in again.

## How to tell it worked

On the brain, `tailscale status` lists the brain and every other machine you signed in. From another machine on the tailnet, `tailscale ping nova` (with your brain's name) gets an answer.

The two `tailscale serve` lines that let the tailnet reach Nova come later: the brain's set-up prints them when it finishes, and [The brain](brain.md) says when to run them.

## Good to know

- **A brain in an unprivileged LXC container.** Tailscale needs the container to be given the host's `/dev/net/tun` device, or it does not start. That is set on the host, not in the container: [Tailscale's page on unprivileged LXC containers](https://tailscale.com/kb/1130/lxc-unprivileged) says how.
- **The link is only as private as Tailscale makes it.** A satellite and the brain prove to each other that they hold the same password, and the password itself never crosses. After that, Nova encrypts nothing: what the microphone hears and what Nova answers cross as they are, and Tailscale's encryption between your machines is the whole protection. The brain listens on its own machine alone, and `tailscale serve` is the one way in. Do not open the brain's port 10400 to anything else: no port forward on your router, no tunnel, no proxy.
- **Who can reach what.** Unless you have changed your tailnet's access rules, any device signed in to it can reach the brain's two ports. A satellite still needs its own password, and the settings page lets in only the Tailscale logins you name.
- **One account.** Machines signed in to different Tailscale accounts are on different tailnets and do not see each other.
