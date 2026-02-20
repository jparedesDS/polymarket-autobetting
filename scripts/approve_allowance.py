"""
Aprueba USDC.e Y tokens CTF (condicionales) para que Polymarket (Exchange) pueda operar.
Una o dos transacciones on-chain en Polygon.

  ① USDC.e → Exchange: necesario para COMPRAR (BUY orders)
  ② CTF.setApprovalForAll(Exchange, true): necesario para VENDER (SELL / bail-out)
     Sin esto, las ventas fallan con "not enough balance / allowance".

Basta ejecutarlo UNA VEZ por wallet. El approve es ilimitado y permanente.

Uso: python scripts/approve_allowance.py

Requisitos: .env con POLYMARKET_PRIVATE_KEY. Opcional: POLYGON_RPC.
"""

import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
os.chdir(PROJECT_ROOT)

from dotenv import load_dotenv
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

USDC_ADDRESS     = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
CTF_ADDRESS      = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
EXCHANGE_ADDRESS = "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E"

ERC20_ABI = [
    {"name": "approve",     "type": "function",
     "inputs": [{"name": "spender", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "outputs": [{"type": "bool"}]},
    {"name": "allowance",   "type": "function",
     "inputs": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"}],
     "outputs": [{"type": "uint256"}], "stateMutability": "view"},
]

ERC1155_ABI = [
    {"name": "setApprovalForAll", "type": "function",
     "inputs": [{"name": "operator", "type": "address"}, {"name": "approved", "type": "bool"}],
     "outputs": []},
    {"name": "isApprovedForAll",  "type": "function",
     "inputs": [{"name": "account", "type": "address"}, {"name": "operator", "type": "address"}],
     "outputs": [{"type": "bool"}], "stateMutability": "view"},
]


def send_tx(w3, account, fn_call, desc: str) -> bool:
    """Build, sign and send a transaction. Returns True if success."""
    nonce = w3.eth.get_transaction_count(account.address)
    tx = fn_call.build_transaction({
        "from": account.address,
        "gas": 100_000,
        "nonce": nonce,
        "chainId": 137,
    })
    signed = account.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    print(f"  Tx enviada ({desc}): {tx_hash.hex()}")
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=90)
    if receipt["status"] == 1:
        print(f"  ✓ {desc} OK")
        return True
    else:
        print(f"  ✗ {desc} FALLÓ — revisa en polygonscan.com")
        return False


def main():
    pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk:
        print("Falta POLYMARKET_PRIVATE_KEY en .env")
        sys.exit(1)

    from web3 import Web3
    from web3.middleware import ExtraDataToPOAMiddleware
    from eth_account import Account
    from src.polygon_rpc import get_polygon_w3

    w3 = get_polygon_w3(timeout=15)
    w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    if not w3.is_connected():
        print("No se pudo conectar a ningún Polygon RPC. Revisa POLYGON_RPC en .env o red.")
        sys.exit(1)

    account = Account.from_key(pk)
    wallet  = account.address
    exchange = Web3.to_checksum_address(EXCHANGE_ADDRESS)

    usdc = w3.eth.contract(address=Web3.to_checksum_address(USDC_ADDRESS), abi=ERC20_ABI)
    ctf  = w3.eth.contract(address=Web3.to_checksum_address(CTF_ADDRESS),  abi=ERC1155_ABI)

    # --- Estado actual ---
    usdc_allowance = usdc.functions.allowance(wallet, exchange).call()
    ctf_approved   = ctf.functions.isApprovedForAll(wallet, exchange).call()
    pol_balance    = w3.eth.get_balance(wallet)

    print("=" * 60)
    print(f"Wallet : {wallet}")
    print(f"POL gas: {w3.from_wei(pol_balance, 'ether'):.4f} POL")
    print()
    print(f"① USDC.e allowance : {'✓ OK (ilimitado)' if usdc_allowance > 10**24 else f'{usdc_allowance/1e6:.2f} USDC  ← NECESITA APPROVE'}")
    print(f"② CTF setApprovalForAll : {'✓ OK' if ctf_approved else '✗ NO APROBADO  ← NECESITA APPROVE (para poder vender/bail-out)'}")
    print("=" * 60)

    need_usdc = usdc_allowance <= 10**24
    need_ctf  = not ctf_approved

    if not need_usdc and not need_ctf:
        print("\nTodo OK. No se necesitan transacciones.")
        return

    if pol_balance < w3.to_wei(0.002, "ether"):
        print(f"\nAdvertencia: poco POL ({w3.from_wei(pol_balance, 'ether'):.4f}). Puede no alcanzar para gas.")

    auto_approve = (
        os.getenv("AUTO_APPROVE", "").strip().lower() in ("1", "true", "yes") or
        os.getenv("PLACE_45_AUTO_APPROVE", "").strip().lower() in ("1", "true", "yes")
    )

    if not auto_approve:
        print()
        if need_usdc:
            print("  → Enviar approve USDC.e (ilimitado) al Exchange")
        if need_ctf:
            print("  → Enviar CTF.setApprovalForAll(Exchange, true)  [necesario para SELL/bail-out]")
        r = input("\n¿Enviar transacciones? [s/N]: ").strip().lower()
        if r not in ("s", "si", "y", "yes"):
            print("Cancelado.")
            return

    ok = True
    if need_usdc:
        print("\nAprobando USDC.e...")
        ok = send_tx(w3, account, usdc.functions.approve(exchange, 2**256 - 1), "USDC approve") and ok

    if need_ctf:
        print("\nAprobando CTF (necesario para SELL/bail-out)...")
        ok = send_tx(w3, account, ctf.functions.setApprovalForAll(exchange, True), "CTF setApprovalForAll") and ok

    print()
    if ok:
        print("✓ Aprobaciones listas. Puedes operar (comprar Y vender) en Polymarket.")
        sys.exit(0)
    else:
        print("Alguna transacción falló. Revisa arriba y en polygonscan.com")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Error:", e)
        import traceback
        traceback.print_exc()
        sys.exit(1)
