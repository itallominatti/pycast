"""Built-in Django ecosystem plugin (SES, Storages, Spectacular, Filters, nh3, orjson, crypto)."""


class DjangoEcosystemPlugin:
    """Maps common Django/production Python libraries to native Rust crates."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "django_ecosystem"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock production Django companion libraries."""
        return frozenset(
            {
                "django_filters",
                "drf_spectacular",
                "storages",
                "django_ses",
                "corsheaders",
                "rest_framework_simplejwt",
                "decouple",
                "dotenv",
                "orjson",
                "nh3",
                "dateutil",
                "requests",
                "cryptography",
            }
        )

    def cargo_dependencies(self) -> dict[str, str]:
        """Return native Rust crates covering HTML sanitization, HTTP, OpenAPI, and SES."""
        return {
            "ammonia": '"4"',
            "aws-config": '"1"',
            "aws-sdk-sesv2": '"1"',
            "utoipa": '{ version = "5", features = ["axum_extras"] }',
        }

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level Rust imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit Rust helpers for HTML sanitization (nh3 -> ammonia) and AWS SES email."""
        return (
            "pub fn pycast_nh3_clean(html: String) -> String {\n"
            "    ammonia::clean(&html)\n"
            "}\n\n"
            "pub async fn pycast_ses_send(\n"
            "    to: String,\n"
            "    subject: String,\n"
            "    body: String,\n"
            ") -> Result<String, AppError> {\n"
            "    let config = aws_config::load_from_env().await;\n"
            "    let client = aws_sdk_sesv2::Client::new(&config);\n"
            '    let from = std::env::var("DEFAULT_FROM_EMAIL")\n'
            '        .unwrap_or_else(|_| "noreply@example.com".to_string());\n'
            "    let content = aws_sdk_sesv2::types::EmailContent::builder()\n"
            "        .simple(\n"
            "            aws_sdk_sesv2::types::Message::builder()\n"
            "                .subject(\n"
            "                    aws_sdk_sesv2::types::Content::builder()\n"
            "                        .data(subject)\n"
            "                        .build()\n"
            "                        .unwrap(),\n"
            "                )\n"
            "                .body(\n"
            "                    aws_sdk_sesv2::types::Body::builder()\n"
            "                        .text(\n"
            "                            aws_sdk_sesv2::types::Content::builder()\n"
            "                                .data(body)\n"
            "                                .build()\n"
            "                                .unwrap(),\n"
            "                        )\n"
            "                        .build(),\n"
            "                )\n"
            "                .build(),\n"
            "        )\n"
            "        .build();\n"
            "    let resp = client\n"
            "        .send_email()\n"
            "        .from_email_address(from)\n"
            "        .destination(\n"
            "            aws_sdk_sesv2::types::Destination::builder()\n"
            "                .to_addresses(to)\n"
            "                .build(),\n"
            "        )\n"
            "        .content(content)\n"
            "        .send()\n"
            "        .await\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            "    Ok(resp.message_id().unwrap_or_default().to_string())\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """No extra custom types required."""
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate nh3.clean, orjson.dumps, decouple.config, and django_ses.send_email."""
        if callee == "nh3.clean" and len(args) == 1:
            return f"pycast_nh3_clean({args[0]})"
        if callee == "orjson.dumps" and len(args) == 1:
            return f"serde_json::to_string(&{args[0]}).unwrap_or_default()"
        if callee in {"config", "decouple.config"} and len(args) >= 1:
            default = args[1] if len(args) > 1 else '"".to_string()'
            return f"std::env::var(&{args[0]}).unwrap_or_else(|_| {default})"
        if callee == "django_ses.send_email" and len(args) == 3:
            return f"pycast_ses_send({args[0]}, {args[1]}, {args[2]}).await?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No receiver-specific overrides required."""
        return None
