"""Built-in Boto3 plugin mapping AWS S3 and SQS calls to native Rust AWS SDK crates."""


class Boto3Plugin:
    """Translates typed boto3 S3/SQS calls to aws-sdk-s3 and aws-sdk-sqs."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "boto3"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock boto3 imports."""
        return frozenset({"boto3"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require AWS Rust SDK crates."""
        return {
            "aws-config": '"1"',
            "aws-sdk-s3": '"1"',
            "aws-sdk-sqs": '"1"',
        }

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit async AWS S3/SQS helper functions."""
        return (
            "pub async fn pycast_s3_put(\n"
            "    bucket: String,\n"
            "    key: String,\n"
            "    body: String,\n"
            ") -> Result<String, AppError> {\n"
            "    let config = aws_config::load_from_env().await;\n"
            "    let client = aws_sdk_s3::Client::new(&config);\n"
            "    client\n"
            "        .put_object()\n"
            "        .bucket(&bucket)\n"
            "        .key(&key)\n"
            "        .body(body.into_bytes().into())\n"
            "        .send()\n"
            "        .await\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            '    Ok(format!("s3://{}/{}", bucket, key))\n'
            "}\n\n"
            "pub async fn pycast_sqs_send(\n"
            "    queue_url: String,\n"
            "    message: String,\n"
            ") -> Result<String, AppError> {\n"
            "    let config = aws_config::load_from_env().await;\n"
            "    let client = aws_sdk_sqs::Client::new(&config);\n"
            "    let resp = client\n"
            "        .send_message()\n"
            "        .queue_url(&queue_url)\n"
            "        .message_body(&message)\n"
            "        .send()\n"
            "        .await\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            "    Ok(resp.message_id().unwrap_or_default().to_string())\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map S3Client and SQSClient marker types."""
        if type_name == "S3Client":
            return "aws_sdk_s3::Client"
        if type_name == "SQSClient":
            return "aws_sdk_sqs::Client"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate boto3.s3_put(bucket, key, body) and boto3.sqs_send(queue, msg)."""
        if callee == "boto3.s3_put" and len(args) == 3:
            return f"pycast_s3_put({args[0]}, {args[1]}, {args[2]}).await?"
        if callee == "boto3.sqs_send" and len(args) == 2:
            return f"pycast_sqs_send({args[0]}, {args[1]}).await?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """Translate put_object/send_message calls on S3Client/SQSClient."""
        if receiver_type == "S3Client" and method == "put_object" and len(args) == 3:
            return f"pycast_s3_put({args[0]}, {args[1]}, {args[2]}).await?"
        if receiver_type == "SQSClient" and method == "send_message" and len(args) == 2:
            return f"pycast_sqs_send({args[0]}, {args[1]}).await?"
        return None
