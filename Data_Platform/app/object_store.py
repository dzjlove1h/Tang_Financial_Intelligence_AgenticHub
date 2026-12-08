import os
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

BUCKET = "tang-content"


@lru_cache
def client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["OBJECT_ENDPOINT"],
        region_name="us-east-1",
        aws_access_key_id=os.environ["OBJECT_ACCESS_KEY"],
        aws_secret_access_key=os.environ["OBJECT_SECRET_KEY"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            read_timeout=10,
            retries={"max_attempts": 2},
        ),
    )


def ensure_bucket(bucket: str = BUCKET) -> None:
    s3 = client()
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        try:
            s3.create_bucket(Bucket=bucket)
        except ClientError as failure:
            if failure.response["Error"]["Code"] not in (
                "BucketAlreadyOwnedByYou",
                "BucketAlreadyExists",
            ):
                raise
