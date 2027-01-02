# Public-Facing HTTPS Web Console Guide (Cloudflare Tunnel)

This guide explains how to expose `web_console/` publicly over **HTTPS** from the on-site CIT Desktop with **zero open router or firewall ports**, **mandatory TOTP 2FA**, **brute-force rate limiting**, and **strict single-controller enforcement (R8)**.

---

## Security Layers Enforced Automatically
1. **Zero inbound ports:** `web_console` binds strictly to `127.0.0.1:8765` on the CIT Desktop; `cloudflared` connects outbound over TLS to Cloudflare's edge.
2. **Mandatory 2FA (PRD R1):** `REQUIRE_TOTP=true` enforces Operator Token + 6-digit RFC 6238 TOTP (Google Authenticator / Authy) with single-use replay prevention. Static Bearer tokens are blocked when `REQUIRE_TOTP=true`.
3. **Brute-force protection:** Max `5` failed login attempts per client IP (`CF-Connecting-IP`) per `10` minutes -> `429 Too Many Requests`.
4. **Hardened HTTPS headers & cookies:** `Secure`, `HttpOnly`, `SameSite=Strict`, 8-hour signed session expiry, `HSTS`, `CSP`, `X-Frame-Options: DENY`, `X-Robots-Tag: noindex`, `/robots.txt` `Disallow: /`, and OpenAPI/Swagger disabled.
5. **Single controller & device locks (PRD R2/R8/R9):** Exclusive lease rejects a 2nd simultaneous browser (`409 Conflict`), paired USB serial is verified on every session, and Maintenance/Blocker states block control immediately (`423 Locked`).

---

## Option A — Instant Public HTTPS URL (Testing right now, 2 minutes)

On the **CIT Desktop** (normal or Admin PowerShell):
```powershell
cd C:\ai_dev\cit_mobile
git pull origin main
.\web_console\start-public-tunnel.ps1
```
1. On first run, it installs `cloudflared` (if missing), generates your local `web_console\.env`, and prints your **Operator Token** and **TOTP 2FA Key** (`it-lead`).
2. Add the **TOTP 2FA Key** to **Google Authenticator / Authy** (`+` -> **Enter a setup key** -> Time-based).
3. Copy the printed **`https://<random>.trycloudflare.com`** URL and open it in Chrome/Safari on **any** phone or computer (no Tailscale or RustDesk required!).

---

## Option B — Permanent Custom Domain (Recommended for Daily Production, e.g. `https://phone.citcoding.com`)

1. Open **Cloudflare Zero Trust Dashboard** (`https://one.dash.cloudflare.com`) -> **Networks -> Tunnels -> Create a tunnel -> Cloudflared**.
2. Name it `cit-phone-station` and copy the **Tunnel Token**.
3. Under **Public Hostname**, add:
   - **Subdomain / Domain:** `phone.citcoding.com` (using your Cloudflare-managed domain)
   - **Service Type:** `HTTP` -> **URL:** `127.0.0.1:8765`
4. *(Recommended extra layer)* Under **Access -> Applications -> Self-hosted**, add a Cloudflare Access policy for `phone.citcoding.com` allowing ONLY authorized CIT emails (e.g., `@citcoding.com` via Google/Email OTP).
5. Run on the **CIT Desktop**:
   ```powershell
   cd C:\ai_dev\cit_mobile
   .\web_console\start-public-tunnel.ps1 -TunnelToken "<your-cloudflare-tunnel-token>"
   ```
   *(To run permanently as a Windows Service after reboot, install `cloudflared service install <token>` from an Administrator PowerShell and register `web_console` as a Startup Scheduled Task running `127.0.0.1:8765`.)*
