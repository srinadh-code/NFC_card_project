"""Presentation-only URL for the shared transactional email logo."""
from django import template
from django.conf import settings

register = template.Library()


@register.simple_tag
def client_logo_url():
    return f"{settings.FRONTEND_URL.rstrip('/')}/branding/vr-gateway-full.png"
