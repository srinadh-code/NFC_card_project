"""Public contact configuration; no provider credentials or message sending."""
import re

from django.core.exceptions import ValidationError


PUBLIC_MESSAGE = "Hello VR's Gateway Team! I would like to know more about your NFC cards and digital identity services. Please assist me."
CUSTOMER_MESSAGE = "Hello VR's Gateway Support Team! I need assistance with my NFC card or digital profile."
PURCHASER_MESSAGE = "Hello VR's Gateway Support Team! I need assistance with my NFC card purchase or order."


def normalize_contact_number(value):
    """Accept Indian mobiles locally; require explicit country codes otherwise."""
    value = (value or "").strip()
    if not value:
        return ""
    if not re.fullmatch(r"\+?[0-9 ()-]+", value):
        raise ValidationError("Use an international number with country code; extensions are not supported.")
    digits = re.sub(r"[ ()-]", "", value).lstrip("+")
    if not value.startswith(("+", "00")):
        if re.fullmatch(r"[6-9][0-9]{9}", digits):
            return "+91" + digits
        raise ValidationError("Enter a 10-digit Indian mobile number or an international number starting with + or 00.")
    if digits.startswith("00"):
        digits = digits[2:]
    if not re.fullmatch(r"[1-9][0-9]{7,14}", digits):
        raise ValidationError("Enter 8–15 digits including the country code, without a leading national zero.")
    if digits.startswith("91") and not re.fullmatch(r"91[6-9][0-9]{9}", digits):
        raise ValidationError("Enter a valid 10-digit Indian mobile number after +91.")
    return "+" + digits


def validate_contact_number(value):
    normalize_contact_number(value)
