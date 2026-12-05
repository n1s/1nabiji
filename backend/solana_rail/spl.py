from __future__ import annotations

import struct

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey

SYSTEM_PROGRAM_ID = Pubkey.from_string("11111111111111111111111111111111")
TOKEN_PROGRAM_ID = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
ASSOCIATED_TOKEN_PROGRAM_ID = Pubkey.from_string(
    "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
)
MEMO_PROGRAM_ID = Pubkey.from_string("MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr")
RENT_SYSVAR_ID = Pubkey.from_string("SysvarRent111111111111111111111111111111111")

SPL_MINT_ACCOUNT_SIZE = 82
SPL_MULTISIG_ACCOUNT_SIZE = 355


def derive_associated_token_address(owner: Pubkey, mint: Pubkey) -> Pubkey:
    ata, _bump = Pubkey.find_program_address(
        [bytes(owner), bytes(TOKEN_PROGRAM_ID), bytes(mint)],
        ASSOCIATED_TOKEN_PROGRAM_ID,
    )
    return ata


def system_create_account(
    payer: Pubkey,
    new_account: Pubkey,
    lamports: int,
    space: int,
    owner_program: Pubkey,
) -> Instruction:
    # SystemInstruction::CreateAccount tag = 0 (u32 LE) + lamports (u64 LE) + space (u64 LE) + owner (32 bytes)
    data = struct.pack("<IQQ", 0, lamports, space) + bytes(owner_program)
    return Instruction(
        program_id=SYSTEM_PROGRAM_ID,
        data=data,
        accounts=[
            AccountMeta(pubkey=payer, is_signer=True, is_writable=True),
            AccountMeta(pubkey=new_account, is_signer=True, is_writable=True),
        ],
    )


def system_transfer(from_pubkey: Pubkey, to_pubkey: Pubkey, lamports: int) -> Instruction:
    # SystemInstruction::Transfer tag = 2 (u32 LE) + lamports (u64 LE)
    data = struct.pack("<IQ", 2, lamports)
    return Instruction(
        program_id=SYSTEM_PROGRAM_ID,
        data=data,
        accounts=[
            AccountMeta(pubkey=from_pubkey, is_signer=True, is_writable=True),
            AccountMeta(pubkey=to_pubkey, is_signer=False, is_writable=True),
        ],
    )


def spl_initialize_mint2(
    mint: Pubkey,
    decimals: int,
    mint_authority: Pubkey,
    freeze_authority: Pubkey | None = None,
) -> Instruction:
    # TokenInstruction::InitializeMint2 = 20
    if freeze_authority is None:
        data = bytes([20, decimals]) + bytes(mint_authority) + bytes([0]) + bytes(32)
    else:
        data = bytes([20, decimals]) + bytes(mint_authority) + bytes([1]) + bytes(freeze_authority)
    return Instruction(
        program_id=TOKEN_PROGRAM_ID,
        data=data,
        accounts=[
            AccountMeta(pubkey=mint, is_signer=False, is_writable=True),
        ],
    )


def spl_initialize_multisig2(
    multisig: Pubkey,
    signers: list[Pubkey],
    m: int = 2,
) -> Instruction:
    """TokenInstruction::InitializeMultisig2 = 19 + u8 m (threshold)."""
    if not (1 <= m <= len(signers) <= 11):
        raise ValueError(f"Invalid multisig threshold m={m} for n={len(signers)} signers")
    data = bytes([19, m])
    accounts = [AccountMeta(pubkey=multisig, is_signer=False, is_writable=True)]
    for s in signers:
        accounts.append(AccountMeta(pubkey=s, is_signer=False, is_writable=False))
    return Instruction(program_id=TOKEN_PROGRAM_ID, data=data, accounts=accounts)


def create_associated_token_account_idempotent(
    payer: Pubkey,
    owner: Pubkey,
    mint: Pubkey,
) -> Instruction:
    ata = derive_associated_token_address(owner, mint)
    return Instruction(
        program_id=ASSOCIATED_TOKEN_PROGRAM_ID,
        data=bytes([1]),  # CreateIdempotent
        accounts=[
            AccountMeta(pubkey=payer, is_signer=True, is_writable=True),
            AccountMeta(pubkey=ata, is_signer=False, is_writable=True),
            AccountMeta(pubkey=owner, is_signer=False, is_writable=False),
            AccountMeta(pubkey=mint, is_signer=False, is_writable=False),
            AccountMeta(pubkey=SYSTEM_PROGRAM_ID, is_signer=False, is_writable=False),
            AccountMeta(pubkey=TOKEN_PROGRAM_ID, is_signer=False, is_writable=False),
        ],
    )


def spl_mint_to(
    mint: Pubkey,
    dest_ata: Pubkey,
    mint_authority: Pubkey,
    amount_base_units: int,
) -> Instruction:
    # TokenInstruction::MintTo = 7 + u64 amount
    data = struct.pack("<BQ", 7, amount_base_units)
    return Instruction(
        program_id=TOKEN_PROGRAM_ID,
        data=data,
        accounts=[
            AccountMeta(pubkey=mint, is_signer=False, is_writable=True),
            AccountMeta(pubkey=dest_ata, is_signer=False, is_writable=True),
            AccountMeta(pubkey=mint_authority, is_signer=True, is_writable=False),
        ],
    )


def spl_approve(
    source_ata: Pubkey,
    delegate: Pubkey,
    owner: Pubkey,
    amount_base_units: int,
) -> Instruction:
    """TokenInstruction::Approve = 4 + u64 amount.

    Signed strictly by `owner` (child_owner) to delegate a bounded allowance to `delegate`.
    """
    data = struct.pack("<BQ", 4, amount_base_units)
    return Instruction(
        program_id=TOKEN_PROGRAM_ID,
        data=data,
        accounts=[
            AccountMeta(pubkey=source_ata, is_signer=False, is_writable=True),
            AccountMeta(pubkey=delegate, is_signer=False, is_writable=False),
            AccountMeta(pubkey=owner, is_signer=True, is_writable=False),
        ],
    )


def spl_revoke(source_ata: Pubkey, owner: Pubkey) -> Instruction:
    """TokenInstruction::Revoke = 5.

    Emergency Freeze Kill Switch: nullifies any delegate immediately on-chain (~0.4s).
    """
    return Instruction(
        program_id=TOKEN_PROGRAM_ID,
        data=bytes([5]),
        accounts=[
            AccountMeta(pubkey=source_ata, is_signer=False, is_writable=True),
            AccountMeta(pubkey=owner, is_signer=True, is_writable=False),
        ],
    )


def spl_transfer_checked(
    source_ata: Pubkey,
    mint: Pubkey,
    dest_ata: Pubkey,
    authority: Pubkey,
    amount_base_units: int,
    decimals: int = 6,
    multisig_signers: list[Pubkey] | None = None,
) -> Instruction:
    """TokenInstruction::TransferChecked = 12 + u64 amount + u8 decimals."""
    data = struct.pack("<BQB", 12, amount_base_units, decimals)
    accounts = [
        AccountMeta(pubkey=source_ata, is_signer=False, is_writable=True),
        AccountMeta(pubkey=mint, is_signer=False, is_writable=False),
        AccountMeta(pubkey=dest_ata, is_signer=False, is_writable=True),
        AccountMeta(
            pubkey=authority,
            is_signer=not bool(multisig_signers),
            is_writable=False,
        ),
    ]
    if multisig_signers:
        for s in multisig_signers:
            accounts.append(AccountMeta(pubkey=s, is_signer=True, is_writable=False))
    return Instruction(program_id=TOKEN_PROGRAM_ID, data=data, accounts=accounts)


def spl_memo(text: str, signer: Pubkey) -> Instruction:
    payload = text.encode("utf-8")
    if len(payload) > 566:
        payload = payload[:566]
    return Instruction(
        program_id=MEMO_PROGRAM_ID,
        data=payload,
        accounts=[AccountMeta(pubkey=signer, is_signer=True, is_writable=False)],
    )
