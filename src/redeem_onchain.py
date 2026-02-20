"""
Un solo redeem on-chain (sin relayer): firma y envía la tx; pagas gas en POL.
Usado por place_45 (auto on 429) y por scripts/redeem_manual_onchain.py.
Si un RPC devuelve 400/error, prueba con otros RPCs de la lista.
Lista base: la que usaba redeem_manual_onchain (ankr, publicnode, 1rpc, drpc…).
"""

import os

CTF_ADDRESS = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"
USDC_ADDRESS = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
NEG_RISK_ADAPTER = "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296"
CHAIN_ID = 137

# Lista de RPCs para redeem on-chain (base de redeem_manual_onchain; drpc al final porque a veces da 400)
REDEEM_ONCHAIN_RPC_URLS = [
    "https://polygon-rpc.com",
    "https://rpc.ankr.com/polygon",
    "https://polygon-bor-rpc.publicnode.com",
    "https://1rpc.io/matic",
    "https://polygon.drpc.org",
]


def _rpc_urls() -> list[str]:
    """RPCs para redeem on-chain: env opcional primero, luego lista base sin duplicados."""
    primary = (os.getenv("POLYGON_RPC", "") or "").strip()
    urls = [primary] if primary else []
    for u in REDEEM_ONCHAIN_RPC_URLS:
        if u not in urls:
            urls.append(u)
    return urls if urls else REDEEM_ONCHAIN_RPC_URLS


def redeem_one_market_onchain(condition_id: str, neg_risk: bool) -> tuple[bool, str | None, float | None]:
    """
    Envía una tx de redeem on-chain. Retorna (éxito, tx_hash, gas_pol).
    Requiere POLYMARKET_PRIVATE_KEY y POL en Polygon para gas.
    Si un RPC devuelve 400/error, prueba con el siguiente.
    """
    from web3 import Web3
    from eth_abi import encode
    from eth_account import Account

    pk = os.environ.get("POLYMARKET_PRIVATE_KEY", "").strip()
    if not pk:
        return (False, None, None)

    account = Account.from_key(pk)

    if neg_risk:
        cond_bytes = bytes.fromhex(condition_id[2:] if condition_id.startswith("0x") else condition_id)
        selector = Web3.keccak(text="redeemPositions(bytes32,uint256[])")[:4]
        params = encode(["bytes32", "uint256[]"], [cond_bytes, [2**256 - 1, 2**256 - 1]])
        target = NEG_RISK_ADAPTER
    else:
        cond_bytes = bytes.fromhex(condition_id[2:] if condition_id.startswith("0x") else condition_id)
        selector = Web3.keccak(text="redeemPositions(address,bytes32,bytes32,uint256[])")[:4]
        params = encode(
            ["address", "bytes32", "bytes32", "uint256[]"],
            [Web3.to_checksum_address(USDC_ADDRESS), b"\x00" * 32, cond_bytes, [1, 2]],
        )
        target = Web3.to_checksum_address(CTF_ADDRESS)

    calldata = "0x" + (selector + params).hex()
    timeout = 15

    # Nonce y gas desde el primer RPC de la lista que responda (misma lista que para enviar)
    nonce = None
    gas_price = None
    for url in _rpc_urls():
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": timeout}))
            nonce = w3.eth.get_transaction_count(account.address, "pending")
            gas_price = w3.eth.gas_price
            break
        except Exception:
            continue
    if nonce is None or gas_price is None:
        raise RuntimeError("No se pudo conectar a ningún RPC para nonce/gas. Revisa POLYGON_RPC o red.")
    tx = {
        "from": account.address,
        "to": target,
        "data": calldata,
        "value": 0,
        "gas": 300_000,
        "gasPrice": int(gas_price * 1.1),
        "chainId": CHAIN_ID,
        "nonce": nonce,
    }
    signed = account.sign_transaction(tx)

    last_err = None
    for url in _rpc_urls():
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": timeout}))
            tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
            gas_used = receipt.get("gasUsed", 0)
            if hasattr(gas_used, "to_wei"):
                gas_used = int(gas_used)
            eff_price = receipt.get("effectiveGasPrice") or tx["gasPrice"]
            if hasattr(eff_price, "to_wei"):
                eff_price = int(eff_price)
            cost_wei = gas_used * eff_price
            cost_pol = float(w3.from_wei(cost_wei, "ether"))
            return (True, tx_hash.hex(), cost_pol)
        except Exception as e:
            last_err = e
            err_str = str(e).strip()
            # Si es 400, probar otro RPC (algunos nodos rechazan la tx)
            if "400" in err_str or "Bad Request" in err_str:
                continue
            # Otros errores (ej. insufficient funds): no tiene sentido probar más RPCs
            if "insufficient" in err_str.lower() or "funds" in err_str.lower() or "gas" in err_str.lower():
                raise
            continue

    if last_err is not None:
        err_msg = str(last_err).strip()
        if "400" in err_msg or "Bad Request" in err_msg:
            raise RuntimeError(
                "RPC 400 en todos los nodos (revisa POL para gas en Polygon). "
                "Fallback: python scripts/redeem_manual_onchain.py --all"
            ) from last_err
        raise last_err
    return (False, None, None)
