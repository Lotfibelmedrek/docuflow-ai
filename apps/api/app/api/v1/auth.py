
import ipaddress
import secrets
import uuid
from datetime import timedelta

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import get_current_auth, get_current_user
from app.core.config import settings
from app.core.tokens import hash_token
from app.core.database import get_db
from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.models.auth_session import AuthSession
from app.models.membership import Membership
from app.models.oauth_account import OAuthAccount
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import (
    AuthResponse,
    CurrentUserResponse,
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    SessionListResponse,
    TokenResponse,
    VerifyEmailRequest,
)
from app.services.audit_service import record_audit_event
from app.services.auth_service import (
    InvalidGoogleCredential,
    build_auth_response,
    create_workspace,
    get_primary_workspace,
    verify_google_credential,
)
from app.services.auth_token_service import (
    EMAIL_VERIFICATION,
    PASSWORD_RESET,
    InvalidAuthToken,
    consume_token,
    issue_token,
)
from app.services.email_service import (
    send_password_reset_email,
    send_verification_email,
)
from app.services.rate_limit import (
    LoginRateLimited,
    check_login_rate_limit,
    record_login_attempt,
)
from app.services.throttling import (
    RateLimitExceeded,
    enforce_rate_limit,
)
from app.services.session_service import (
    InvalidRefreshToken,
    RefreshTokenInProgress,
    RefreshTokenReuseDetected,
    create_session,
    get_active_sessions,
    revoke_all_sessions,
    revoke_session,
    revoke_session_by_token,
    rotate_session,
)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"],
)


def invalid_credentials() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password",
        headers={"WWW-Authenticate": "Bearer"},
    )


def email_not_verified() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "email_not_verified",
            "message": (
                "Verify your email address before signing in."
            ),
        },
    )


def too_many_requests(exc: RateLimitExceeded) -> HTTPException:
    """Build a generic 429 response that never reveals account existence."""

    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many requests. Please try again later.",
        headers={
            "Retry-After": str(exc.retry_after_seconds),
        },
    )


def _valid_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _is_private_peer(host: str) -> bool:
    address = _valid_ip(host)

    if address is None:
        return False

    parsed = ipaddress.ip_address(address)

    return parsed.is_loopback or parsed.is_private


def _trusted_proxy_request(request: Request) -> bool:
    """Return True only for a private peer presenting the proxy secret."""

    if not settings.trust_forwarded_headers:
        return False

    peer = request.client.host if request.client else None

    if peer is None or not _is_private_peer(peer):
        return False

    secret = settings.docuflow_proxy_secret

    if secret is None:
        return False

    provided = request.headers.get("x-docuflow-proxy-secret")

    if not provided:
        return False

    return secrets.compare_digest(
        provided,
        secret.get_secret_value(),
    )


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else None

    if _trusted_proxy_request(request):
        real_ip = request.headers.get("x-real-ip")

        if real_ip:
            candidate = _valid_ip(real_ip)

            if candidate is not None:
                return candidate[:45]

        forwarded_for = request.headers.get("x-forwarded-for")

        if forwarded_for:
            # Use the right-most address: it is the one added by the
            # closest trusted proxy, not a client-supplied prefix.
            for part in reversed(forwarded_for.split(",")):
                candidate = _valid_ip(part)

                if candidate is not None:
                    return candidate[:45]

    if peer is None:
        return "unknown"

    return peer[:45]


def request_user_agent(request: Request) -> str | None:
    value = request.headers.get("user-agent")

    if not value:
        return None

    return value[:512]


async def enforce_email_request_limits(
    db: AsyncSession,
    request: Request,
    *,
    scope: str,
    email: str,
) -> None:
    """Throttle endpoints that send an email, per address and per IP."""

    window_seconds = 15 * 60
    ip_address = client_ip(request)

    await enforce_rate_limit(
        db,
        bucket=f"auth.{scope}.email",
        key=email,
        limit=settings.email_request_rate_limit_per_15_minutes,
        window_seconds=window_seconds,
    )

    await enforce_rate_limit(
        db,
        bucket=f"auth.{scope}.ip",
        key=ip_address,
        limit=settings.email_request_ip_rate_limit_per_15_minutes,
        window_seconds=window_seconds,
    )


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    data: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Register a user and send an email verification link."""

    try:
        await enforce_rate_limit(
            db,
            bucket="auth.register.ip",
            key=client_ip(request),
            limit=settings.register_rate_limit_per_hour,
            window_seconds=60 * 60,
        )

    except RateLimitExceeded as exc:
        await db.commit()
        raise too_many_requests(exc) from exc

    # Persist the counter immediately: the rest of the handler may not
    # write anything (e.g. unknown email), and should not lose the count.
    await db.commit()

    email = str(data.email).strip().lower()

    existing_user = await db.scalar(
        select(User).where(func.lower(User.email) == email)
    )

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    try:
        password_hash = await run_in_threadpool(
            hash_password,
            data.password,
        )

        user = User(
            email=email,
            full_name=data.full_name.strip(),
            password_hash=password_hash,
            is_active=True,
            is_verified=False,
        )

        db.add(user)
        await db.flush()

        organization, _ = await create_workspace(
            db,
            user,
            data.organization_name,
        )

        await record_audit_event(
            db,
            "user.registered",
            actor_user_id=user.id,
            organization_id=organization.id,
            metadata={"email": email},
        )

        verification_token = await issue_token(
            db,
            user.id,
            EMAIL_VERIFICATION,
            timedelta(
                hours=settings.email_verification_expire_hours
            ),
        )

        await db.commit()
        await db.refresh(user)

    except IntegrityError as exc:
        await db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account or workspace already exists",
        ) from exc

    except Exception:
        await db.rollback()
        raise

    await send_verification_email(
        user.email,
        verification_token,
    )

    return {
        "message": (
            "Check your inbox to verify your email address."
        ),
        "email": user.email,
        "verification_required": True,
    }


@router.post(
    "/login",
    response_model=AuthResponse,
)
async def login(
    data: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Authenticate a verified user using email and password."""

    email = str(data.email).strip().lower()
    ip_address = client_ip(request)

    try:
        await check_login_rate_limit(
            db,
            email,
            ip_address,
        )

    except LoginRateLimited as exc:
        await record_audit_event(
            db,
            "user.login_blocked",
            metadata={"email": email, "ip_address": ip_address},
        )
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
            headers={
                "Retry-After": str(exc.retry_after_seconds),
            },
        ) from exc

    user = await db.scalar(
        select(User).where(func.lower(User.email) == email)
    )

    password_valid = False

    if user is not None and user.password_hash is not None:
        password_valid = await run_in_threadpool(
            verify_password,
            data.password,
            user.password_hash,
        )

    if user is None or not password_valid:
        await record_login_attempt(
            db,
            email,
            ip_address,
            succeeded=False,
        )
        await record_audit_event(
            db,
            "user.login_failed",
            actor_user_id=user.id if user is not None else None,
            metadata={"email": email, "ip_address": ip_address},
        )
        await db.commit()
        raise invalid_credentials()

    if not user.is_active:
        await record_login_attempt(
            db,
            email,
            ip_address,
            succeeded=False,
        )
        await record_audit_event(
            db,
            "user.login_rejected_disabled",
            actor_user_id=user.id,
            metadata={"email": email, "ip_address": ip_address},
        )
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is disabled",
        )

    if (
        settings.require_email_verification
        and not user.is_verified
    ):
        await record_login_attempt(
            db,
            email,
            ip_address,
            succeeded=True,
        )
        await record_audit_event(
            db,
            "user.login_rejected_unverified",
            actor_user_id=user.id,
            metadata={"email": email, "ip_address": ip_address},
        )
        await db.commit()

        raise email_not_verified()

    workspace_data = await get_primary_workspace(db, user.id)

    if workspace_data is None:
        await record_login_attempt(
            db,
            email,
            ip_address,
            succeeded=True,
        )
        await record_audit_event(
            db,
            "user.login_rejected_no_workspace",
            actor_user_id=user.id,
            metadata={"email": email, "ip_address": ip_address},
        )
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No organization is associated with this account",
        )

    membership, organization = workspace_data

    await record_login_attempt(
        db,
        email,
        ip_address,
        succeeded=True,
    )

    session, refresh_token = await create_session(
        db,
        user.id,
        request_user_agent(request),
        ip_address,
    )

    await record_audit_event(
        db,
        "user.login_succeeded",
        actor_user_id=user.id,
        organization_id=organization.id,
        metadata={"email": email, "ip_address": ip_address},
    )

    await db.commit()

    return build_auth_response(
        user,
        membership,
        organization,
        session.id,
        refresh_token,
    )


@router.post(
    "/google",
    response_model=AuthResponse,
)
async def google_login(
    data: GoogleLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Authenticate through a verified Google ID token."""

    try:
        await enforce_rate_limit(
            db,
            bucket="auth.google.ip",
            key=client_ip(request),
            limit=settings.google_login_rate_limit_per_15_minutes,
            window_seconds=15 * 60,
        )

    except RateLimitExceeded as exc:
        await db.commit()
        raise too_many_requests(exc) from exc

    await db.commit()

    try:
        claims = await run_in_threadpool(
            verify_google_credential,
            data.credential,
        )

    except InvalidGoogleCredential as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google authentication failed",
        ) from exc

    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google identity verification is temporarily unavailable",
        ) from exc

    google_sub = str(claims["sub"])
    email = str(claims["email"]).strip().lower()

    full_name = str(
        claims.get("name") or email.split("@")[0]
    ).strip()[:160]

    oauth_account = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == "google",
            OAuthAccount.provider_user_id == google_sub,
        )
    )

    if oauth_account is not None:
        user = await db.get(User, oauth_account.user_id)

        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account is unavailable",
            )

        if (
            settings.require_email_verification
            and not user.is_verified
        ):
            raise email_not_verified()

        workspace_data = await get_primary_workspace(db, user.id)

        if workspace_data is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No organization is associated with this account",
            )

        membership, organization = workspace_data

        session, refresh_token = await create_session(
            db,
            user.id,
            request_user_agent(request),
            client_ip(request),
        )

        await record_audit_event(
            db,
            "user.google_login_succeeded",
            actor_user_id=user.id,
            organization_id=organization.id,
            metadata={"email": user.email},
        )

        await db.commit()

        return build_auth_response(
            user,
            membership,
            organization,
            session.id,
            refresh_token,
        )

    # Do not silently link Google to an existing password account.
    existing_user = await db.scalar(
        select(User).where(func.lower(User.email) == email)
    )

    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "An account with this email already exists. "
                "Sign in using your existing method first, then "
                "link Google from your security settings."
            ),
        )

    try:
        user = User(
            email=email,
            full_name=full_name,
            password_hash=None,
            is_active=True,
            is_verified=True,
        )

        db.add(user)
        await db.flush()

        organization, membership = await create_workspace(
            db,
            user,
            f"{full_name}'s Workspace",
        )

        oauth_account = OAuthAccount(
            user_id=user.id,
            provider="google",
            provider_user_id=google_sub,
            provider_email=email,
        )

        db.add(oauth_account)

        session, refresh_token = await create_session(
            db,
            user.id,
            request_user_agent(request),
            client_ip(request),
        )

        await record_audit_event(
            db,
            "user.registered",
            actor_user_id=user.id,
            organization_id=organization.id,
            metadata={"email": email, "provider": "google"},
        )
        await record_audit_event(
            db,
            "user.google_login_succeeded",
            actor_user_id=user.id,
            organization_id=organization.id,
            metadata={"email": email, "provider": "google"},
        )

        await db.commit()

        await db.refresh(user)
        await db.refresh(organization)
        await db.refresh(membership)

        return build_auth_response(
            user,
            membership,
            organization,
            session.id,
            refresh_token,
        )

    except IntegrityError as exc:
        await db.rollback()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account creation conflict. Please try again.",
        ) from exc

    except Exception:
        await db.rollback()
        raise


@router.post(
    "/verify-email",
    response_model=AuthResponse,
)
async def verify_email(
    data: VerifyEmailRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Verify an email address and start an authenticated session."""

    try:
        token = await consume_token(
            db,
            data.token,
            EMAIL_VERIFICATION,
        )

    except InvalidAuthToken as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token",
        ) from exc

    user = await db.get(User, token.user_id)

    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token",
        )

    user.is_verified = True

    workspace_data = await get_primary_workspace(db, user.id)

    if workspace_data is None:
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No organization is associated with this account",
        )

    membership, organization = workspace_data

    session, refresh_token = await create_session(
        db,
        user.id,
        request_user_agent(request),
        client_ip(request),
    )

    await record_audit_event(
        db,
        "user.email_verified",
        actor_user_id=user.id,
        metadata={"email": user.email},
    )

    await db.commit()

    return build_auth_response(
        user,
        membership,
        organization,
        session.id,
        refresh_token,
    )


@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def resend_verification(
    data: ResendVerificationRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Send a new verification link when the account needs one."""

    email = str(data.email).strip().lower()

    try:
        await enforce_email_request_limits(
            db,
            request,
            scope="resend",
            email=email,
        )

    except RateLimitExceeded as exc:
        await db.commit()
        raise too_many_requests(exc) from exc

    await db.commit()

    user = await db.scalar(
        select(User).where(func.lower(User.email) == email)
    )

    verification_token: str | None = None

    if (
        user is not None
        and user.is_active
        and not user.is_verified
    ):
        verification_token = await issue_token(
            db,
            user.id,
            EMAIL_VERIFICATION,
            timedelta(
                hours=settings.email_verification_expire_hours
            ),
        )

        await record_audit_event(
            db,
            "user.verification_resent",
            actor_user_id=user.id,
            metadata={"email": email},
        )

        await db.commit()

    if verification_token is not None:
        await send_verification_email(
            user.email,
            verification_token,
        )

    return {
        "message": (
            "If the account exists and is not verified, "
            "a verification email has been sent."
        )
    }


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Send a password reset link without revealing account existence."""

    email = str(data.email).strip().lower()

    try:
        await enforce_email_request_limits(
            db,
            request,
            scope="forgot",
            email=email,
        )

    except RateLimitExceeded as exc:
        await db.commit()
        raise too_many_requests(exc) from exc

    await db.commit()

    user = await db.scalar(
        select(User).where(func.lower(User.email) == email)
    )

    reset_token: str | None = None

    if (
        user is not None
        and user.is_active
        and user.password_hash is not None
    ):
        reset_token = await issue_token(
            db,
            user.id,
            PASSWORD_RESET,
            timedelta(
                minutes=settings.password_reset_expire_minutes
            ),
        )

        await record_audit_event(
            db,
            "user.password_reset_requested",
            actor_user_id=user.id,
            metadata={"email": email},
        )

        await db.commit()

    if reset_token is not None:
        await send_password_reset_email(
            user.email,
            reset_token,
        )

    return {
        "message": (
            "If the account exists, a password reset email has been sent."
        )
    }


@router.post(
    "/reset-password",
    response_model=MessageResponse,
)
async def reset_password(
    data: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
):
    """Set a new password and revoke every existing session."""

    try:
        token = await consume_token(
            db,
            data.token,
            PASSWORD_RESET,
        )

    except InvalidAuthToken as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token",
        ) from exc

    user = await db.get(User, token.user_id)

    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token",
        )

    user.password_hash = await run_in_threadpool(
        hash_password,
        data.new_password,
    )

    # A successful reset also proves ownership of the email address.
    user.is_verified = True

    await revoke_all_sessions(
        db,
        user.id,
        reason="password_reset",
    )

    await record_audit_event(
        db,
        "user.password_reset_completed",
        actor_user_id=user.id,
        metadata={"email": user.email},
    )

    await db.commit()

    return {
        "message": (
            "Your password has been updated. "
            "You can now sign in."
        )
    }


@router.post(
    "/refresh",
    response_model=TokenResponse,
)
async def refresh_access_token(
    data: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    """Rotate a refresh token and issue a new access token."""

    try:
        session, refresh_token = await rotate_session(
            db,
            data.refresh_token,
        )

    except RefreshTokenReuseDetected as exc:
        await record_audit_event(
            db,
            "auth.refresh_reuse_detected",
            metadata={"reason": "refresh_token_reuse"},
        )
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=(
                "Refresh token reuse detected. "
                "All sessions have been revoked."
            ),
        ) from exc

    except RefreshTokenInProgress as exc:
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Refresh token rotation already in progress. "
                "Please retry the request."
            ),
        ) from exc

    except InvalidRefreshToken as exc:
        await record_audit_event(
            db,
            "auth.refresh_rejected",
            metadata={"reason": "invalid_or_expired_token"},
        )
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        ) from exc

    user = await db.get(User, session.user_id)

    if (
        user is None
        or not user.is_active
        or (
            settings.require_email_verification
            and not user.is_verified
        )
    ):
        await revoke_all_sessions(
            db,
            session.user_id,
            reason="account_unavailable",
        )
        await record_audit_event(
            db,
            "auth.refresh_rejected",
            actor_user_id=session.user_id,
            metadata={"reason": "account_unavailable"},
        )
        await db.commit()

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    await db.commit()

    return {
        "access_token": create_access_token(
            user.id,
            session.id,
        ),
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_expire_minutes * 60,
    }


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(
    data: LogoutRequest,
    db: AsyncSession = Depends(get_db),
):
    """Revoke the session associated with a refresh token."""

    token_hash = hash_token(data.refresh_token)

    session_user_id = await db.scalar(
        select(AuthSession.user_id).where(
            or_(
                AuthSession.refresh_token_hash == token_hash,
                AuthSession.previous_token_hash == token_hash,
            )
        )
    )

    await revoke_session_by_token(
        db,
        data.refresh_token,
        reason="logout",
    )

    await record_audit_event(
        db,
        "user.logout",
        actor_user_id=session_user_id,
        metadata={"reason": "logout"},
    )

    await db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout_all(
    auth: tuple[User, AuthSession] = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Revoke every session for the authenticated user."""

    user, _ = auth

    await revoke_all_sessions(
        db,
        user.id,
        reason="logout_all",
    )

    await record_audit_event(
        db,
        "user.logout_all",
        actor_user_id=user.id,
        metadata={"reason": "logout_all"},
    )

    await db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/sessions",
    response_model=SessionListResponse,
)
async def list_sessions(
    auth: tuple[User, AuthSession] = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """List the authenticated user's active sessions."""

    user, current_session = auth

    sessions = await get_active_sessions(db, user.id)

    return {
        "sessions": [
            {
                "id": session.id,
                "user_agent": session.user_agent,
                "ip_address": session.ip_address,
                "created_at": session.created_at,
                "last_used_at": session.last_used_at,
                "expires_at": session.expires_at,
                "current": session.id == current_session.id,
            }
            for session in sessions
        ]
    }


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def revoke_user_session(
    session_id: uuid.UUID,
    auth: tuple[User, AuthSession] = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Revoke one of the authenticated user's sessions."""

    user, _ = auth

    revoked = await revoke_session(
        db,
        session_id,
        user.id,
        reason="user_revoked",
    )

    if not revoked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    await record_audit_event(
        db,
        "user.session_revoked",
        actor_user_id=user.id,
        metadata={"session_id": str(session_id)},
    )

    await db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/google/link",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def link_google_account(
    data: GoogleLoginRequest,
    auth: tuple[User, AuthSession] = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
):
    """Link a Google identity to the authenticated account."""

    user, _ = auth

    try:
        claims = await run_in_threadpool(
            verify_google_credential,
            data.credential,
        )

    except InvalidGoogleCredential as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google authentication failed",
        ) from exc

    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google identity verification is temporarily unavailable",
        ) from exc

    google_sub = str(claims["sub"])
    google_email = str(claims["email"]).strip().lower()

    if google_email != user.email.lower():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The Google account email does not match "
                "your DocuFlow email address"
            ),
        )

    existing_link = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == "google",
            OAuthAccount.provider_user_id == google_sub,
        )
    )

    if existing_link is not None:
        if existing_link.user_id == user.id:
            return Response(
                status_code=status.HTTP_204_NO_CONTENT
            )

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This Google account is already linked "
                "to another user"
            ),
        )

    user_link = await db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == "google",
            OAuthAccount.user_id == user.id,
        )
    )

    if user_link is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "A Google account is already linked "
                "to this user"
            ),
        )

    db.add(
        OAuthAccount(
            user_id=user.id,
            provider="google",
            provider_user_id=google_sub,
            provider_email=google_email,
        )
    )

    await record_audit_event(
        db,
        "user.google_linked",
        actor_user_id=user.id,
        metadata={"email": google_email},
    )

    await db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=CurrentUserResponse,
)
async def get_me(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the authenticated user and their active workspaces."""

    result = await db.execute(
        select(Membership, Organization)
        .join(
            Organization,
            Organization.id == Membership.organization_id,
        )
        .where(
            Membership.user_id == current_user.id,
            Organization.is_active.is_(True),
        )
        .order_by(Membership.created_at.asc())
    )

    workspace_rows = result.all()

    return {
        "id": current_user.id,
        "email": current_user.email,
        "full_name": current_user.full_name,
        "is_verified": current_user.is_verified,
        "workspaces": [
            {
                "id": organization.id,
                "name": organization.name,
                "slug": organization.slug,
                "role": membership.role,
            }
            for membership, organization in workspace_rows
        ],
    }
