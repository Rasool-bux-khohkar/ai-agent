import ast
import json
import os
import re

from config import get_gemini_api_key
from google import genai


DEFAULT_MODEL = "gemini-2.5-flash"


class ProjectAgentService:
    def __init__(self, api_key=None, model=DEFAULT_MODEL, max_retries=2):
        resolved_api_key = api_key or get_gemini_api_key() or os.getenv("GEMINI_API_KEY")
        if not resolved_api_key:
            raise ValueError("Missing Gemini API key. Set GEMINI_API_KEY in your environment.")

        self.client = genai.Client(api_key=resolved_api_key)
        self.model = model
        self.max_retries = max_retries
        self.last_trace = None

    def generate_project(self, prompt, language_hint="python"):
        return self._generate_json_payload(
            self._build_generate_prompt(prompt, language_hint),
            prompt=prompt,
            language_hint=language_hint,
            mode="generate",
        )

    def fix_project(self, prompt, error="", language_hint="python", context=""):
        return self._generate_json_payload(
            self._build_fix_prompt(prompt, error, language_hint, context=context),
            prompt=prompt,
            error=error,
            language_hint=language_hint,
            context=context,
            mode="fix",
        )

    def _generate_json_payload(self, initial_prompt, prompt, language_hint, mode, error="", context=""):
        current_prompt = initial_prompt
        last_error = None
        trace = {
            "mode": mode,
            "model": self.model,
            "language_hint": language_hint,
            "prompt": prompt,
            "error": error,
            "context": context,
            "attempts": [],
        }

        for attempt in range(self.max_retries + 1):
            response = self.client.models.generate_content(model=self.model, contents=current_prompt)
            response_text = response.text
            attempt_record = {
                "attempt": attempt + 1,
                "prompt_sent": current_prompt,
                "raw_response": response_text,
            }

            try:
                payload = self.clean_project_response(response_text)
                attempt_record["status"] = "success"
                trace["attempts"].append(attempt_record)
                trace["final_payload"] = payload
                self.last_trace = trace
                return payload
            except Exception as exc:
                last_error = exc
                attempt_record["status"] = "parse_error"
                attempt_record["parse_error"] = str(exc)
                trace["attempts"].append(attempt_record)
                if attempt >= self.max_retries:
                    break
                current_prompt = self._build_retry_prompt(
                    mode=mode,
                    prompt=prompt,
                    previous_response=response_text,
                    parse_error=str(exc),
                    error=error,
                    context=context,
                )

        trace["failure"] = self.format_ai_error(last_error or ValueError("Unknown AI generation failure"))
        self.last_trace = trace
        raise ValueError(trace["failure"])

    def clean_project_response(self, response_text):
        try:
            if not response_text or not response_text.strip():
                raise ValueError("Empty response from AI")

            text = response_text.strip()
            fenced_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
            if fenced_match:
                text = fenced_match.group(1).strip()

            json_text = self._extract_json_object(text)
            payload = self._parse_payload(json_text)

            if not isinstance(payload, dict):
                raise ValueError("Project payload must be a JSON object")

            files = payload.get("files")
            if not isinstance(files, list):
                raise ValueError("Project JSON must contain a top-level 'files' array")

            for file in files:
                if not isinstance(file, dict) or "filename" not in file or "content" not in file:
                    raise ValueError("Each file entry must include 'filename' and 'content'")

            return payload
        except Exception as exc:
            raise ValueError(self.format_ai_error(exc)) from exc

    @staticmethod
    def format_ai_error(exc):
        message = str(exc).strip() or exc.__class__.__name__
        lowered = message.lower()

        if "empty response" in lowered:
            return "The AI service returned an empty response. Please try again."
        if "no json object found" in lowered:
            return "The AI response was not in project format. Please try again."
        if "incomplete json object" in lowered or "was never closed" in lowered:
            return "The AI response was cut off before the project finished generating. Please click Generate Project again."
        if "invalid project json" in lowered:
            return "The generated project format was invalid. Please try again."
        if "top-level 'files' array" in lowered or '"files"' in lowered:
            return "The AI response did not include the project files list."

        return f"Project generation failed: {message}"

    @staticmethod
    def detect_language(user_input):
        languages = ["python", "flask", "django", "laravel", "react", "nextjs", "vue"]
        lowered = user_input.lower()
        for lang in languages:
            if lang in lowered:
                return lang
        return "python"

    def _build_generate_prompt(self, prompt, language_hint):
        return f"""
You are a senior {language_hint} developer.
Return the FULL project in JSON format only.

Rules:
- Return valid JSON only
- Do not wrap the JSON in markdown or explanation text
- Escape quotes and newlines correctly inside file content
- Include every required file to satisfy the task

Format:
{{
  "files": [
    {{"filename": "app.py", "content": "..." }},
    {{"filename": "templates/index.html", "content": "..." }},
    {{"filename": "static/style.css", "content": "..."}}
  ]
}}

Task:
{prompt}
"""

    def _build_fix_prompt(self, prompt, error, language_hint, context=""):
        context_block = f"\nCurrent project context:\n{context}\n" if context else ""
        return f"""
You are a senior {language_hint} developer.
Fix the project requested by the user.

Original task:
{prompt}

Known error:
{error or 'No runtime error provided.'}
{context_block}
Return only valid JSON in this format:
{{
  "files": [
    {{"filename": "file_path", "content": "updated code"}}
  ]
}}

Rules:
- Return JSON only
- Modify only the files needed for the fix
- Preserve existing working behavior
"""

    def _build_retry_prompt(self, mode, prompt, previous_response, parse_error, error="", context=""):
        if mode == "generate":
            task_block = f"Original task:\n{prompt}\n"
        else:
            context_block = f"\nCurrent project context:\n{context}\n" if context else ""
            task_block = (
                f"Original task:\n{prompt}\n"
                f"Known error:\n{error or 'No runtime error provided.'}\n"
                f"{context_block}"
            )

        return f"""
You previously attempted to return a project as JSON, but your response was invalid.

{task_block}
Parser error:
{parse_error}

Your invalid response:
{previous_response}

Return the corrected result as valid JSON only.

Format:
{{
  "files": [
    {{"filename": "file_path", "content": "file contents"}}
  ]
}}

Rules:
- No markdown fences
- No explanation text
- Escape quotes and newlines correctly
- Ensure the JSON object is complete
"""

    @staticmethod
    def _extract_json_object(text):
        start = text.find("{")
        if start == -1:
            raise ValueError("No JSON object found in AI response")

        depth = 0
        in_string = False
        escape = False

        for index in range(start, len(text)):
            char = text[index]

            if escape:
                escape = False
                continue

            if char == "\\" and in_string:
                escape = True
                continue

            if char == '"':
                in_string = not in_string
                continue

            if in_string:
                continue

            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return text[start : index + 1]

        raise ValueError("Incomplete JSON object in AI response")

    @staticmethod
    def _parse_payload(json_text):
        try:
            return json.loads(json_text)
        except json.JSONDecodeError:
            return ast.literal_eval(json_text)
