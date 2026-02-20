"""
auto_approve.py — Auto-aprobación de allowances en Polygon para Polymarket.

Comprueba y aprueba (si es necesario) dos allowances:
  ① USDC.e → Exchange (necesario para colocar órdenes BUY)
  ② CTF.setApprovalForAll (necesario para SELL / bail-out)

Uso desde los bots:
    from src.utils.auto_approve import ensure_allowances
    ok = await ensure_allowances(private_key, log=log)

Activar en .env:
    PLACE_45_AUTO_APPROVE=true
    PLACE_45_5M_AUTO_APPROVE=true
"""

import asyncio
import logging
import os

USDC_ADDRESS     = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
CTF_ADDRESS      = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
EXCHANGE_ADDRESS = "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E"

ERC20_ABI = [
    {"name": "approve",   "type": "function",
     "inputs": [{"name": "spender", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "outputs": [{"type": "bool"}]},
    {"name": "allowance", "type": "function",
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

# Umbral "aprobación ilimitada": si USDC allowance > este valor se considera OK
_UNLIMITED_THRESHOLD = 10 ** 24


def _send_tx_sync(w3, account, fn_call, desc: str, log: logging.Logger) -> bool:
    nonce = w3.eth.get_transaction_count(account.address)
    tx = fn_call.build_transaction({
        "from": account.address,
        "gas": 100_000,
        "nonce": nonce,
        "chainId": 137,
    })
    signed = account.sign_transaction(tx)
    tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
    log.info("[AUTO-APPROVE] Tx enviada (%s): %s", desc, tx_hash.hex())
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
    if receipt["status"] == 1:
        log.info("[AUTO-APPROVE] ✓ %s confirmada", desc)
        return True
    log.error("[AUTO-APPROVE] ✗ %s FALLÓ — revisa en polygonscan.com", desc)
    return False


def check_and_approve_sync(private_key: str, log: logging.Logger) -> tuple[bool, str]:
    """Versión síncrona. Returns (ok, message)."""
    try:
        from web3 import Web3
        from web3.middleware import ExtraDataToPOAMiddleware
        from eth_account import Account
        import sys
        import os as _os
        sys.path.insert(0, _os.path.join(_os.path.dirname(__file__), "..", ".."))
        from src.polygon_rpc import get_polygon_w3

        w3 = get_polygon_w3(timeout=15)
        w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        if not w3.is_connected():
            return False, "No se pudo conectar a Polygon RPC (sin gas/red)"

        account  = Account.from_key(private_key)
        exchange = Web3.to_checksum_address(EXCHANGE_ADDRESS)
        usdc = w3.eth.contract(address=Web3.to_checksum_address(USDC_ADDRESS), abi=ERC20_ABI)
        ctf  = w3.eth.contract(address=Web3.to_checksum_address(CTF_ADDRESS),  abi=ERC1155_ABI)

        usdc_allow  = usdc.functions.allowance(account.address, exchange).call()
        ctf_ok      = ctf.functions.isApprovedForAll(account.address, exchange).call()
        pol_balance = w3.eth.get_balance(account.address)

        log.info("[AUTO-APPROVE] USDC allow=%s | CTF=%s | POL gas=%.4f",
                 "OK" if usdc_allow > _UNLIMITED_THRESHOLD else f"{usdc_allow/1e6:.2f}",
                 "OK" if ctf_ok else "FALTA",
                 w3.from_wei(pol_balance, "ether"))

        if pol_balance < w3.to_wei(0.002, "ether"):
            return False, f"POL insuficiente para gas ({w3.from_wei(pol_balance, 'ether'):.4f} POL < 0.002)"

        ok = True
        msgs = []
        if usdc_allow <= _UNLIMITED_THRESHOLD:
            log.info("[AUTO-APPROVE] Aprobando USDC.e → Exchange (ilimitado)...")
            r = _send_tx_sync(w3, account, usdc.functions.approve(exchange, 2**256 - 1),
                              "USDC approve", log)
            ok = ok and r
            msgs.append("USDC " + ("✓" if r else "✗"))

        if not ctf_ok:
            log.info("[AUTO-APPROVE] Aprobando CTF setApprovalForAll → Exchange...")
            r = _send_tx_sync(w3, account, ctf.functions.setApprovalForAll(exchange, True),
                              "CTF setApprovalForAll", log)
            ok = ok and r
            msgs.append("CTF " + ("✓" if r else "✗"))

        if not msgs:
            return True, "Allowances ya OK (sin transacciones necesarias)"
        return ok, "  ".join(msgs)

    except Exception as e:
        log.error("[AUTO-APPROVE] Error: %s", e)
        return False, str(e)


async def ensure_allowances(private_key: str, log: logging.Logger) -> bool:
    """
    Comprueba y aprueba allowances de forma asíncrona (usa asyncio.to_thread).
    Retorna True si todo quedó OK.
    """
    ok, msg = await asyncio.to_thread(check_and_approve_sync, private_key, log)
    if ok:
        log.info("[AUTO-APPROVE] %s", msg)
    else:
        log.error("[AUTO-APPROVE] Fallo: %s", msg)
    return ok
