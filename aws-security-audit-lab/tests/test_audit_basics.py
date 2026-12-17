from src.audit_basics import audit_s3_bucket, audit_multiple_buckets


def test_compliant_bucket():

    settings = {
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True,
    }

    findings = audit_s3_bucket("secure-bucket", settings)

    assert findings == []


def test_insecure_bucket():

    settings = {
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": False,
        "RestrictPublicBuckets": True,
    }

    findings = audit_s3_bucket("insecure-bucket", settings)

    assert len(findings) == 1

    assert findings[0]["status"] == "NON_COMPLIANT"


def test_missing_configuration():

    findings = audit_s3_bucket("missing-config-bucket", None)

    assert len(findings) == 1

    assert findings[0]["status"] == "REVIEW_REQUIRED"


def test_multiple_disabled_settings():

    settings = {
        "BlockPublicAcls": False,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": False,
        "RestrictPublicBuckets": True,
    }

    findings = audit_s3_bucket("test-bucket", settings)

    assert len(findings) == 1

    assert findings[0]["details"] == ["BlockPublicAcls", "BlockPublicPolicy"]


def test_audit_multiple_buckets():

    buckets = [
        {
            "name": "secure-bucket",
            "public_access_block": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        },
        {
            "name": "insecure-bucket",
            "public_access_block": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": False,
                "RestrictPublicBuckets": True,
            },
        },
    ]

    findings = audit_multiple_buckets(buckets)

    assert len(findings) == 1

    assert findings[0]["resource_id"] == "insecure-bucket"


def test_empty_bucket_list():

    findings = audit_multiple_buckets([])

    assert findings == []
