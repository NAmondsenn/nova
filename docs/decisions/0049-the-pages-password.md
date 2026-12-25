# 0049: The settings page behind a password, through a reverse proxy

27 October 2026 · Status: In use (changed by [0037](0037-approval-for-big-actions.md)) · Agreed with the user, on 26 and 27 October

Written up on 22 December 2026, before 1.0.0, from its design and the code: it was built without a record of its own.

**Context.** The settings page ([0009](0009-the-settings-page.md)) listens on the brain alone, behind Tailscale, which says whose each request is. The user wanted it at an address of his own as well, through Nginx Proxy Manager (NPM), so that it opens at home on a device without Tailscale: "i can just add password protection if needs be", and then, "password first". A request through a proxy carries no Tailscale login, and all of them come from the proxy's address, while the page can change every key Nova has. Without a check of its own, anything on the network could have used it.

**Decision.**

1. **A second port, for the proxy alone.** `settings_page.proxy_port` is off until it is set, and answers only the addresses in `settings_page.proxy_from`. Anything else gets a bare 403 before what it sent is looked at. Tailscale's header is never believed there, whatever it says. The Tailscale address stays as it was, with no password.
2. **One password, Nova's own,** set on the page under Keys as "Page password (for the public address)", at least 12 characters long. It has to be set at the Tailscale address first: until then nobody gets in through the proxy. It is kept only as a salted scrypt hash, in a file only Nova's user can read, and is never logged. A new one logs out every device, and through the proxy it also needs the current one, so a login left open somewhere can't lock its owner out.
3. **A login lasts 30 days** from when it was made, however much it is used, in a cookie which scripts can't read and which is only sent over HTTPS. Nova keeps a hash of each login's token and never the token. "Log out" ends this device's, and "Log out everywhere" ends them all, from either address: that is what to do about a lost phone.
4. **Wrong passwords slow down.** After 5 in a row from one device its tries are refused for a minute, unchecked. After 30 in a minute from all of them together, every try is. The Tailscale address is never slowed.
5. **Before a login only the page's own files are served,** which are public in this repository, so the login form is the page's own.

**Turned down.**

- *The proxy's own password.* With Nova's, the proxy needs nothing but a plain host set up in it.
- *One count of wrong tries for everybody.* Any device on the network could then keep the user locked out. The count is each device's, with the shared one only as a backstop.
- *Accounts, and a way to recover the password.* One person uses it, and the Tailscale address can always set a new one.

**Not part of this.** Reaching the page from the internet. The proxy keeps its own list of who may use the address, the home network and the tailnet here.

**Hardware.** None shapes this.

**Since.** This was decided with a login through the proxy able to do everything the Tailscale address can, as the user asked. It no longer can. [0037](0037-approval-for-big-actions.md) keeps everything to do with approvals, and adding, removing or giving a password to a satellite, to the Tailscale address, as those need more proof than a password. The addresses Nova sends its keys to (Home Assistant's, Navidrome's, SoulSync's, MQTT's and ntfy's), the plans' repository and the page's own address are changed only there too.

On 25 December 2026 the user asked for his own address to do everything again. His proxy lets in only his home network and his tailnet, so the Tailscale address kept nobody out that the password address would let in, and he had never asked for the limits. They stay as they are for a new install, whose address may be on the internet, and `settings_page.proxy_everything` lifts them all. It is switched on only at the Tailscale address, with an approval once there is a way to give one, so a stolen password can't switch it on. A passkey is still asked for wherever one was. The first password is still set at the Tailscale address, and so is a forgotten one.

[The settings page](../settings-page.md#at-an-address-of-your-own-through-nginx-proxy-manager) has how to set it up.
