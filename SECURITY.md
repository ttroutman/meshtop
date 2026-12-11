# Reporting a security issue

Use [GitHub's private vulnerability report form](https://github.com/ttroutman/meshtop/security/advisories/new) to contact the maintainers. Keep sensitive findings out of public issues and pull requests.

Include the affected MeshTop version or commit, platform, data source and potential impact. If possible, give a minimal reproduction using synthetic data. Report the problem as soon as you can, even if you have only a partial reproduction.

Examples include a private message appearing in a channel view, a credential leaking through a helper response, or a received name causing the terminal to execute a control sequence.

## Protect station data

- Use a local test fixture or the offline demo. Avoid testing against an operating repeater or transmitting test traffic.
- Omit tokens, keys, real message text, device identifiers and precise locations, even in a private report. Keep original archives and configuration files on the station.
- Review screenshots and terminal output before sharing. A live view can reveal station names, Wi-Fi networks, sender names and routes. Use `meshtop --demo --snapshot` for a shareable example of the layout.
