#!/usr/bin/env python3
"""Resuelve un username de Polymarket (@lesstidy, lesstidy) a wallet address vía Gamma API.

Uso:
  python scripts/tools/resolve_polymarket_username.py lesstidy
  python scripts/tools/resolve_polymarket_username.py @lesstidy

Si encuentra el perfil, imprime la address para usar con study_trader.py.
"""
import sys
import httpx

GAMMA_URL = "https://gamma-api.polymarket.com"


def main():
    if len(sys.argv) < 2:
        print("Uso: python resolve_polymarket_username.py <username>")
        print("Ejemplo: python resolve_polymarket_username.py lesstidy")
        sys.exit(1)
    q = sys.argv[1].strip().lstrip("@")
    try:
        r = httpx.get(
            f"{GAMMA_URL}/public-search",
            params={"q": q, "search_profiles": "true", "limit_per_type": 10},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        print(f"Error pidiendo Gamma API: {e}")
        sys.exit(1)

    profiles = data.get("profiles") or []
    if not profiles:
        print(f"No se encontraron perfiles para '{q}'.")
        print(f"Puedes buscar la address manualmente en polymarket.com/@{q} (Activity o enlace del perfil).")
        sys.exit(1)

    q_lower = q.lower()
    def _address(p: dict) -> str | None:
        a = p.get("address") or p.get("wallet")
        if a:
            return str(a)
        i = p.get("id")
        if isinstance(i, str) and i.startswith("0x"):
            return i
        return None

    # Preferir perfil cuyo username coincida exactamente (case-insensitive)
    for p in profiles:
        address = _address(p)
        if address and (p.get("username") or "").strip().lower() == q_lower:
            print(address)
            print(f"# username: {(p.get('username') or p.get('name') or '').strip()}", file=sys.stderr)
            print("\nPara estudiar su actividad:", file=sys.stderr)
            print(f"  python scripts/tools/study_trader.py {address}", file=sys.stderr)
            return
    for p in profiles:
        address = _address(p)
        if address:
            print(address)
            if p.get("username") or p.get("name"):
                print(f"# username: {(p.get('username') or p.get('name') or '').strip()}", file=sys.stderr)
            print("\nPara estudiar su actividad:", file=sys.stderr)
            print(f"  python scripts/tools/study_trader.py {address}", file=sys.stderr)
            return
    print(f"Perfiles encontrados pero sin 'address' en la respuesta. Keys: {list(profiles[0].keys())}")
    sys.exit(1)


if __name__ == "__main__":
    main()
