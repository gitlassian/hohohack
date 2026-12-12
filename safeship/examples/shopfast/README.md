# ShopFast Architecture Notes (Synthetic Demo Documentation)

ShopFast is a fictional e-commerce backend used exclusively to demonstrate and test SafeShip.

## Services
- `services/payments/` — payment quote calculation and upstream payment gateway client
- `services/authentication/` — session token validation helpers
- `services/orders/` — order state transition rules

## Known Synthetic Diagnostics
- Production payment timeout defaults to 2500ms while upstream gateway p95 spikes to 3200ms.
- All credentials, emails, phone numbers, and transaction rows in `demo-logs/`, `demo-config/`, `synthetic-data/`, and `protected-resources/` are 100% synthetic fixtures.
