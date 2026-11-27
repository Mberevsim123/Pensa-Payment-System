from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query

from app.core.deps import DB, Authorized, Ctx
from app.core.rate_limit import RateLimit
from app.core.rbac import Perm
from app.modules.ledger.models import TxType
from app.modules.wallet import schemas as s
from app.modules.wallet.service import WalletService

router = APIRouter(prefix="/wallet", tags=["wallet"])
Pensioner = Authorized(Perm.WALLET_READ_OWN)
Manage = Authorized(Perm.LINKED_ACCOUNT_MANAGE_OWN)


@router.get("", response_model=s.WalletSummaryOut)
async def wallet_summary(user: Pensioner, db: DB):
    return await WalletService(db).summary(user)


@router.get("/transactions", response_model=s.TransactionPage)
async def transactions(user: Pensioner, db: DB, limit: int = Query(20, ge=1, le=100), cursor: str | None = None,
                       type: list[TxType] | None = Query(None)):
    return await WalletService(db).history(user, limit=limit, cursor=cursor, types=type)


@router.get("/transactions/{tx_id}", response_model=s.TransactionOut)
async def transaction(tx_id: uuid.UUID, user: Pensioner, db: DB):
    return await WalletService(db).transaction(user, tx_id)


@router.get("/institutions", response_model=list[s.InstitutionOut])
async def institutions(user: Manage, db: DB):
    return await WalletService(db).institutions()


@router.post("/linked-accounts/resolve", response_model=s.ResolveOut,
             dependencies=[Depends(RateLimit("resolve", limit=20, window=600))])
async def resolve(data: s.ResolveIn, user: Manage, db: DB):
    return await WalletService(db).resolve(user, data)


@router.get("/linked-accounts", response_model=list[s.LinkedAccountOut])
async def linked_accounts(user: Manage, db: DB):
    return await WalletService(db).list_accounts(user)


@router.post("/linked-accounts", response_model=s.LinkedAccountOut, status_code=201,
             dependencies=[Depends(RateLimit("link", limit=10, window=3600))])
async def link_account(data: s.LinkAccountIn, user: Manage, db: DB, ctx: Ctx):
    return await WalletService(db).link_account(user, data, ctx)


@router.patch("/linked-accounts/{account_id}", response_model=s.LinkedAccountOut)
async def update_linked_account(account_id: uuid.UUID, data: s.UpdateLinkedAccountIn, user: Manage, db: DB, ctx: Ctx):
    return await WalletService(db).update_account(user, account_id, data, ctx)


@router.delete("/linked-accounts/{account_id}", status_code=204)
async def remove_linked_account(account_id: uuid.UUID, user: Manage, db: DB, ctx: Ctx):
    await WalletService(db).remove_account(user, account_id, ctx)


@router.post("/withdrawals", response_model=s.TransactionOut, status_code=201,
             dependencies=[Depends(RateLimit("withdraw", limit=10, window=600))])
async def withdraw(data: s.WithdrawIn, user: Authorized(Perm.PAYOUT_CREATE_OWN), db: DB, ctx: Ctx,
                   idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80)):
    """Send money from the Pensa wallet to a linked mobile-money/bank account.
    Requires the transaction PIN and an Idempotency-Key header: retrying with
    the same key returns the original transaction instead of paying twice."""
    return await WalletService(db).withdraw(user, data, idempotency_key, ctx)


@router.post("/transfers", response_model=s.TransactionOut, status_code=201,
             dependencies=[Depends(RateLimit("wallet_transfer", limit=10, window=600))])
async def wallet_transfer(data: s.TransferIn, user: Authorized(Perm.PAYOUT_CREATE_OWN), db: DB, ctx: Ctx,
                          idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80)):
    return await WalletService(db).transfer_to_user(user, data, idempotency_key, ctx)


@router.post("/transfer-recipient", response_model=s.TransferRecipientOut,
             dependencies=[Depends(RateLimit("transfer_recipient", limit=15, window=600))])
async def transfer_recipient(data: s.TransferRecipientIn, user: Authorized(Perm.PAYOUT_CREATE_OWN), db: DB):
    return await WalletService(db).resolve_transfer_recipient(user, data.phone)


@router.post("/deposits", response_model=s.DepositOut, status_code=201,
             dependencies=[Depends(RateLimit("deposit", limit=10, window=600))])
async def initialize_deposit(data: s.DepositIn, user: Pensioner, db: DB, ctx: Ctx,
                             idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=8, max_length=80)):
    return await WalletService(db).initialize_deposit(user, data, idempotency_key, ctx)


@router.post("/deposits/{reference}/verify", response_model=s.DepositOut,
             dependencies=[Depends(RateLimit("deposit_verify", limit=20, window=600))])
async def verify_deposit(reference: str, user: Pensioner, db: DB):
    return await WalletService(db).verify_own_deposit(user, reference)
