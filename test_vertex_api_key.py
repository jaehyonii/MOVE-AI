"""
Vertex AI 테스트 스크립트 (ADC 방식)

개인(Gmail) 계정 프로젝트는 조직(Organization)이 없어서 서비스 계정
바인딩 API 키로 Vertex AI를 호출할 수 없습니다 (Google 정책상 원천 차단).
그래서 API 키 대신 ADC(Application Default Credentials)를 씁니다.

사전 준비:
  pip install --upgrade google-genai python-dotenv
  gcloud auth application-default login   # 브라우저 로그인 1회

.env 파일 (이 스크립트와 같은 폴더에 생성, 민감정보 아님):
  GOOGLE_CLOUD_PROJECT=your-project-id
  GOOGLE_CLOUD_LOCATION=us-central1

실행 방법:
  python test_vertex_api_key.py
"""
import os
from dotenv import load_dotenv
from google import genai

load_dotenv()  # 같은 폴더의 .env 파일을 읽어 환경변수로 등록

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT")
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")


def main():
    if not PROJECT_ID:
        print("⚠️  .env 파일에서 GOOGLE_CLOUD_PROJECT를 찾지 못했습니다.")
        print("   스크립트와 같은 폴더에 .env 파일을 만들고 아래처럼 입력했는지 확인하세요:")
        print("   GOOGLE_CLOUD_PROJECT=your-project-id")
        print("   GOOGLE_CLOUD_LOCATION=us-central1")
        return

    try:
        client = genai.Client(vertexai=True, project=PROJECT_ID, location=LOCATION)

        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents="Vertex AI 연결 테스트입니다. '연결 성공'이라고만 답해주세요.",
        )

        print("✅ 연결 성공!")
        print("응답:", response.text)

    except Exception as e:
        print("❌ 요청 실패")
        print(f"에러 타입: {type(e).__name__}")
        print(f"에러 내용: {e}")
        print("\n다음을 확인해보세요:")
        print("  1. 터미널에서 'gcloud auth application-default login'을 실행했는지")
        print("  2. .env의 GOOGLE_CLOUD_PROJECT 값이 실제 프로젝트 ID와 일치하는지")
        print("  3. 해당 프로젝트에서 Vertex AI API가 활성화되어 있는지")
        print("  4. 로그인한 구글 계정에 해당 프로젝트의 'Vertex AI User' 권한이 있는지")


if __name__ == "__main__":
    main()
