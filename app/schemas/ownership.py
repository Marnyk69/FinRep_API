from datetime import datetime
from app.schemas.common import OwnershipShare, Schema


class OwnershipRequest(Schema):
    ownership_share: OwnershipShare = 1


class AccountOwnershipResponse(OwnershipRequest):
    account_id: int
    client_id: int
    created_at: datetime


class AssetOwnershipResponse(OwnershipRequest):
    asset_id: int
    client_id: int
    created_at: datetime


class LiabilityOwnershipResponse(OwnershipRequest):
    liability_id: int
    client_id: int


class OwnerShare(Schema):
    client_id: int
    ownership_share: OwnershipShare
