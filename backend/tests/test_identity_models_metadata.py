"""Metadata and PostgreSQL compilation tests for identity models."""

import backend.app.models

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from backend.app.database.base import Base
from backend.app.models.identity import (
    Address,
    ApiToken,
    User,
    UserAllergen,
    UserProfile,
)


IDENTITY_TABLES = {
    "users",
    "user_profiles",
    "addresses",
    "api_tokens",
    "user_allergens",
}


def constraint_names(table):
    return {constraint.name for constraint in table.constraints}


def find_index(table, name):
    return next(index for index in table.indexes if index.name == name)


def test_all_identity_tables_are_registered():
    assert IDENTITY_TABLES.issubset(Base.metadata.tables.keys())


def test_user_account_and_email_constraints():
    names = constraint_names(User.__table__)

    assert "ck_users_account_type" in names
    assert "ck_users_email_normalized" in names
    assert "ck_users_account_credentials" in names

    email_index = find_index(User.__table__, "uq_users_email")
    assert email_index.unique is True
    assert str(email_index.dialect_options["postgresql"]["where"]) == (
        "email IS NOT NULL"
    )


def test_user_profile_diet_and_budget_constraints():
    names = constraint_names(UserProfile.__table__)

    assert "ck_user_profiles_diet" in names
    assert "ck_user_profiles_budget" in names
    assert UserProfile.user_id.primary_key is True


def test_address_ownership_defaults_and_coordinate_constraints():
    names = constraint_names(Address.__table__)

    assert {
        "ck_addresses_latitude",
        "ck_addresses_longitude",
        "ck_addresses_version",
    }.issubset(names)

    default_index = find_index(
        Address.__table__,
        "uq_addresses_one_default_per_user",
    )
    assert default_index.unique is True
    assert "is_default IS TRUE" in str(
        default_index.dialect_options["postgresql"]["where"]
    )
    assert "is_active IS TRUE" in str(
        default_index.dialect_options["postgresql"]["where"]
    )

    assert Address.lat.nullable is False
    assert Address.lng.nullable is False
    assert Address.version.nullable is False


def test_api_tokens_store_hashes_and_have_expiry_constraints():
    names = constraint_names(ApiToken.__table__)

    assert "uq_api_tokens_token_hash" in names
    assert "ck_api_tokens_hash_format" in names
    assert "ck_api_tokens_type" in names
    assert "ck_api_tokens_expiry" in names

    assert ApiToken.token_hash.type.length == 64
    assert ApiToken.token_hash.nullable is False
    assert ApiToken.expires_at.nullable is False


def test_user_allergens_use_composite_key_and_catalog_reference():
    primary_key_columns = [
        column.name for column in UserAllergen.__table__.primary_key.columns
    ]

    assert primary_key_columns == ["user_id", "allergen_code"]

    allergen_fk = next(
        iter(UserAllergen.__table__.c.allergen_code.foreign_keys)
    )
    assert allergen_fk.target_fullname == "allergen_catalog.code"
    assert allergen_fk.ondelete == "RESTRICT"


def test_identity_tables_compile_for_postgresql():
    for table_name in IDENTITY_TABLES:
        table = Base.metadata.tables[table_name]
        ddl = str(
            CreateTable(table).compile(dialect=postgresql.dialect())
        )
        assert f"CREATE TABLE {table_name}" in ddl
