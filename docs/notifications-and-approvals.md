# Notifications and approvals

## Quiet hours

Quiet hours are the night in which Nova holds back what can wait. They are set on the settings page, under Notifications, and work with or without ntfy.

## ntfy

1. On your ntfy server, make Nova a user with only the access it needs, and a token for it - here with a `homelab` topic for alerts, and `clipboard` and `reminders` for your phone:

   ```bash
   ntfy user add nova
   ntfy access nova homelab rw
   ntfy access nova clipboard wo
   ntfy access nova reminders wo
   ntfy token add nova
   ```
2. Put the token under Keys on the settings page, or on the brain add it to `~/.config/nova/.env` yourself:

   ```
   NTFY_TOKEN=the-token
   ```
3. Say which topic is which in the settings page's Notifications section, or in the brain's `~/.config/nova/config.yaml`:

   ```yaml
   ntfy:
     url: "https://ntfy.example.com"
     alerts: ["homelab"]
     phone: "clipboard"
     reminders: "reminders"
     restarts: "homelab"
   ```

Then restart the brain. What it sends is tagged `nova`, so it never reads its own messages back out.

## Approvals

A big action, such as removing a calendar event, waits for your yes: a passkey on your phone, Windows Hello at the PC or Touch ID at the Mac. See [decision 0037](decisions/0037-approval-for-big-actions.md).

## Good to know

Nova works without ntfy: what would go to your phone is said out loud instead.
