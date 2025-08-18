"""
Configuration file for ChatGPT Product Scraper
Handles environment-based database and application settings
"""

import os
from typing import Dict, Any
from dotenv import load_dotenv

# Ensure .env is loaded before reading environment variables
load_dotenv()

# Load environment variables
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
DEBUG = ENVIRONMENT == "development"

# Database Configuration (legacy Postgres)
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://user:password@db:5432/chatgpt_products")

# Schema configuration based on environment
if ENVIRONMENT == "production":
    DB_SCHEMA = "internal"
    RAW_TABLE = "raw"
    CLICKED_TABLE = "clicked_products"
    DB_CONFIG = {
        "schema": DB_SCHEMA,
        "raw_table": RAW_TABLE,
        "clicked_table": CLICKED_TABLE,
        "raw_full_name": f"{DB_SCHEMA}.{RAW_TABLE}",
        "clicked_full_name": f"{DB_SCHEMA}.{CLICKED_TABLE}",
        "description": "Production database using internal schema"
    }
else:
    DB_SCHEMA = "public"
    RAW_TABLE = "chatgpt_raw"
    CLICKED_TABLE = "chatgpt_clicked_products"
    DB_CONFIG = {
        "schema": DB_SCHEMA,
        "raw_table": RAW_TABLE,
        "clicked_table": CLICKED_TABLE,
        "raw_full_name": f"{DB_SCHEMA}.{RAW_TABLE}",
        "clicked_full_name": f"{DB_SCHEMA}.{CLICKED_TABLE}",
        "description": "Development database using public schema"
    }

# Export full table names for convenience
RAW_TABLE_NAME = DB_CONFIG["raw_full_name"]
CLICKED_TABLE_NAME = DB_CONFIG["clicked_full_name"]

# CORS Configuration
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "https://chat.openai.com,https://chatgpt.com").split(",")

# S3 Storage Configuration (primary storage)
S3_REGION = os.getenv("S3_REGION", "us-west-2")
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_PREFIX = os.getenv("S3_PREFIX", "chatgpt-products")
S3_RAW_PREFIX = os.getenv("S3_RAW_PREFIX", f"{S3_PREFIX}/raw")
S3_CLICKED_PREFIX = os.getenv("S3_CLICKED_PREFIX", f"{S3_PREFIX}/clicked")

# Security Configuration
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-in-production")

# Server Configuration
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))

# Logging Configuration
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO" if ENVIRONMENT == "production" else "DEBUG")

def get_database_info() -> Dict[str, Any]:
    """Get current database configuration information"""
    return {
        "environment": ENVIRONMENT,
        "database_schema": DB_SCHEMA,
        "database_raw_table": DB_CONFIG["raw_table"],
        "database_clicked_table": DB_CONFIG["clicked_table"],
        "raw_table_full_name": DB_CONFIG["raw_full_name"],
        "clicked_table_full_name": DB_CONFIG["clicked_full_name"],
        "database_url": DATABASE_URL.replace(DATABASE_URL.split("@")[0].split(":")[-1], "***") if "@" in DATABASE_URL else "***",
        "description": DB_CONFIG["description"],
        "storage": {
            "provider": "aws-s3",
            "region": S3_REGION,
            "bucket": S3_BUCKET,
            "prefix": S3_PREFIX,
            "raw_prefix": S3_RAW_PREFIX,
            "clicked_prefix": S3_CLICKED_PREFIX,
        }
    }

def is_production() -> bool:
    """Check if running in production environment"""
    return ENVIRONMENT == "production"

def is_development() -> bool:
    """Check if running in development environment"""
    return ENVIRONMENT == "development"

# Print configuration on startup
if __name__ == "__main__":
    print(f"🔧 Configuration loaded for {ENVIRONMENT} environment")
    print(f"📦 S3: bucket={S3_BUCKET or '(unset)'} region={S3_REGION} prefix={S3_PREFIX}")
    print(f"📊 Raw Table: {DB_CONFIG['raw_full_name']}")
    print(f"📊 Clicked Table: {DB_CONFIG['clicked_full_name']}")
    print(f"🌐 CORS Origins: {', '.join(ALLOWED_ORIGINS)}")
    print(f"🔒 Secret Key: {'***' if is_production() else SECRET_KEY}")
else:
    # Print configuration when module is imported
    print(f"🚀 {ENVIRONMENT.upper()} mode: Using S3 bucket={S3_BUCKET or '(unset)'} prefix={S3_PREFIX}")
