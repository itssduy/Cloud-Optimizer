import logging
import os
import time
from functools import wraps

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect

from . import users

log = logging.getLogger(__name__)


def cognito_enabled(user_id, signed_in_at):
    """An old app cookie must not bypass a disabled or reset Cognito account."""
    pool = os.environ.get("COGNITO_USER_POOL_ID")
    if not pool or not isinstance(signed_in_at, (int, float)):
        return False
    client = boto3.client("cognito-idp", region_name=os.environ.get("AWS_REGION", "us-east-1"))
    try:
        profile = client.admin_get_user(UserPoolId=pool, Username=user_id)
    except client.exceptions.UserNotFoundException:
        return False
    except (BotoCoreError, ClientError):
        # Fail closed for both page reads and resource-changing requests.
        log.warning("Could not verify Cognito account status", exc_info=True)
        return False
    changed_at = profile.get("UserLastModifiedDate")
    return (profile.get("Enabled") is True
            and profile.get("UserStatus") in ("CONFIRMED", "EXTERNAL_PROVIDER")
            and changed_at is not None and changed_at.timestamp() <= signed_in_at)


def login(request, user):
    request.session.cycle_key()
    request.session["user_id"] = user["user_id"]
    request.session["signed_in_at"] = time.time()


def logout(request):
    request.session.flush()


def current_user(request):
    if not hasattr(request, "_user"):
        user = None
        user_id = request.session.get("user_id")
        if user_id:
            user = users.get_user(user_id)
            if (not user or user.get("status") != "active"
                    or not cognito_enabled(user_id, request.session.get("signed_in_at"))):
                request.session.flush()
                user = None
        request._user = user
    return request._user


def login_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        request.user_info = current_user(request)
        if not request.user_info:
            if settings.SESSION_COOKIE_NAME in request.COOKIES:
                messages.info(request, "Your session has ended. Sign in again to continue.")
            return redirect("login")
        return view(request, *args, **kwargs)
    return wrapper
