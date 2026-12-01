import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, ClassVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
Amount = Annotated[Decimal, Field(allow_inf_nan=False)]
NonNegative = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
OwnershipShare = Annotated[Decimal, Field(gt=0, le=1, allow_inf_nan=False)]

MAX_TEXT = 10000            # notes and other free text
MAX_NAME = 200              # names, titles, codes
MAX_INTEGER_DIGITS = 24     # amounts
MAX_DECIMAL_PLACES = 24
MAX_BULK = 5000             # rows in one bulk request

# Text that identifies a record: must not be blank.
NAME_FIELDS = {"first_name", "last_name", "name", "title", "code", "account_number"}
# Dates of something that has already happened.
PAST_DATE_FIELDS = {
    "valuation_date", "flow_date", "balance_date", "birth_date", "purchase_date",
    "opened_at", "takeover_date", "aum_date",
}


# Contact details: checked on input only, older rows stay readable.
EMAIL_FIELDS = {"email"}
PHONE_FIELDS = {"phone"}
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
PHONE_PATTERN = re.compile(r"\+?[0-9 ()./-]+")


def _check_text(key, value, limited=True):
    if "\x00" in value:
        raise ValueError(f"{key}: text must not contain the NUL character")
    if not limited:
        return                                   # the field declares its own maximum length
    if key in EMAIL_FIELDS and (len(value) > 320 or EMAIL_PATTERN.fullmatch(value) is None):
        raise ValueError(f"{key} is not a valid e-mail address (send null to clear it)")
    if key in PHONE_FIELDS and (
        len(value) > 40 or PHONE_PATTERN.fullmatch(value) is None or sum(c.isdigit() for c in value) < 3
    ):
        raise ValueError(f"{key} may contain only digits, spaces and + ( ) . / - (send null to clear it)")
    if key in NAME_FIELDS:
        if not value.strip():
            raise ValueError(f"{key} must not be empty")
        if len(value) > MAX_NAME:
            raise ValueError(f"{key} must have at most {MAX_NAME} characters")
    elif len(value) > MAX_TEXT:
        raise ValueError(f"{key} must have at most {MAX_TEXT} characters")


def _check_decimal(key, value):
    text = str(value)
    if len(text) > 64:
        raise ValueError(f"{key}: number is too long")
    try:
        _, digits, exponent = Decimal(text).as_tuple()
    except (InvalidOperation, ValueError):
        return                                   # the field validation reports it
    if not isinstance(exponent, int):
        return                                   # NaN / infinity: rejected by the field
    if len(digits) + exponent > MAX_INTEGER_DIGITS or -exponent > MAX_DECIMAL_PLACES:
        raise ValueError(
            f"{key}: at most {MAX_INTEGER_DIGITS} integer digits and {MAX_DECIMAL_PLACES} decimal places"
        )


def _check_date(key, value):
    try:
        parsed = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except ValueError:
        return                                   # the field validation reports it
    if parsed.year < 1900 or parsed.year > 2200:
        raise ValueError(f"{key} is outside the supported range")
    # One day of tolerance for time zones.
    if key in PAST_DATE_FIELDS and parsed > date.today() + timedelta(days=1):
        raise ValueError(f"{key} must not be in the future")


def _past_date(value: date) -> date:
    if value.year < 1900 or value.year > 2200:
        raise ValueError("date is outside the supported range")
    if value > date.today() + timedelta(days=1):
        raise ValueError("date must not be in the future")
    return value


# A date in the URL (exchange rate, product weights) gets the same rules as
# the dates in request bodies: 1900 or later and not in the future.
PastDate = Annotated[date, AfterValidator(_past_date)]


def contains_nul(value):
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(contains_nul(k) or contains_nul(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(contains_nul(v) for v in value)
    return False


# Output models: never validated by the request rules below.
RESPONSE_SUFFIXES = ("Response", "Summary", "Returns")


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    # Fields that must not be negative on input (set by subclasses).
    non_negative_input: ClassVar[frozenset] = frozenset()
    # Text fields longer than MAX_TEXT by design (an encoded file); their own
    # max_length applies instead.
    large_text_input: ClassVar[frozenset] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def check_request_values(cls, data):
        # Rules for incoming JSON only. Responses are built from database rows
        # (not dicts) and must stay readable even for older data.
        if type(data) is not dict or cls.__name__.endswith(RESPONSE_SUFFIXES):
            return data
        for key, value in data.items():
            field = cls.model_fields.get(key)
            if field is None or value is None or isinstance(value, bool):
                continue
            annotation = str(field.annotation)
            if "Decimal" in annotation and isinstance(value, (str, int, float, Decimal)):
                _check_decimal(key, value)
                if key in cls.non_negative_input:
                    try:
                        negative = Decimal(str(value)) < 0
                    except InvalidOperation:
                        negative = False
                    if negative:
                        raise ValueError(f"{key} must not be negative")
            elif "datetime.date" in annotation and "datetime.datetime" not in annotation:
                _check_date(key, value)
            elif isinstance(value, str):
                _check_text(key, value, limited=key not in cls.large_text_input)
            elif isinstance(value, (dict, list)) and contains_nul(value):
                raise ValueError(f"{key}: text must not contain the NUL character")
        return data


class BulkDeleteRequest(Schema):
    ids: list[int] = Field(min_length=1, max_length=MAX_BULK)
