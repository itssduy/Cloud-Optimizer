from django.conf import settings

from . import users


def sign_in(client, email="m@team.com"):
    """Signs a test client in without going through Cognito."""
    cognito = boto3.client("cognito-idp", region_name="us-east-1")
    pool = cognito.create_user_pool(PoolName="test-users")["UserPool"]["Id"]
    os.environ["COGNITO_USER_POOL_ID"] = pool
    username = f"sub-{email}"
    cognito.admin_create_user(UserPoolId=pool, Username=username, MessageAction="SUPPRESS")
    cognito.admin_set_user_password(UserPoolId=pool, Username=username, Password="Test-password1!", Permanent=True)
    user = users.signed_in(username, email)
    session = client.session
    session["user_id"] = user["user_id"]
    session["signed_in_at"] = time.time()
    session.save()
    client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key
    return user
import os
import time

import boto3
