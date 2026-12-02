# Operations

Node lifecycle is `pending -> installing -> active`, with `failed`, `upgrading`, and `disabled` states. Install verification marks a node installing before server changes; successful register marks it active, while install failure callbacks persist `last_error` for operators.

A failed provisioning command records its operation. Use **Retry install** or **Retry upgrade** on that node to get a fresh one-time command. A service-health failure alone does not offer a reinstall.
