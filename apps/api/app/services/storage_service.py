
import boto3
from botocore.config import Config

from app.core.config import settings


def get_s3_client():
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        verify=settings.s3_ca_bundle or True,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        ),
    )


def ensure_bucket_exists():
    client = get_s3_client()

    try:
        client.head_bucket(Bucket=settings.s3_bucket_name)
    except Exception as error:
        # Some botocore errors (e.g. HTTPClientError/ReadTimeoutError) expose
        # a ``response`` attribute that is None; treat that as "no HTTP
        # response" instead of masking the real error with an AttributeError.
        response = getattr(error, "response", None)
        status_code = None
        if isinstance(response, dict):
            status_code = response.get("ResponseMetadata", {}).get(
                "HTTPStatusCode"
            )

        if status_code == 404:
            client.create_bucket(Bucket=settings.s3_bucket_name)
        else:
            raise

    return True
