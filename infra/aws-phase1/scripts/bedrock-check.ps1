# One Bedrock call from your own AWS login, before deploying. It proves the
# model ID is right and model access is granted (first call may subscribe the model).
# Usage: .\bedrock-check.ps1 [-Model <model-id>]
param([string]$Model = "us.anthropic.claude-haiku-4-5-20251001-v1:0")
. "$PSScriptRoot\common.ps1"
Need aws
$Msg = New-TemporaryFile
'[{"role":"user","content":[{"text":"Reply with the single word: ok"}]}]' | Set-Content -Encoding ascii $Msg
try {
    Exec { aws bedrock-runtime converse --region $Region --model-id $Model --messages "file://$Msg" --query "output.message.content[0].text" --output text }
} finally {
    Remove-Item $Msg
}
