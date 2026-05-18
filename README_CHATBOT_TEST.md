# HiFive 챗봇 테스트 복사본 실행 방법

이 폴더는 원본 프로젝트를 수정하지 않고 만든 테스트 복사본입니다.

## 구성

- `frontend`: Vue 화면 복사본, 회원용 대시보드 오른쪽 하단 챗봇 위젯 추가
- `backend`: Spring Boot 백엔드 복사본
- `chatbot`: Flask 챗봇 복사본, 실제 백엔드 DB 집계 로직 포함

## 실행 순서

### 1. Flask 챗봇 실행

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트\chatbot"
python run_flask_no_reloader.py
```

기준 주소:

```text
http://127.0.0.1:8000
```

### 2. Vue 화면 실행

```bat
cd /d "C:\Users\A\Desktop\챗봇테스트\frontend"
npm run dev -- --host 127.0.0.1
```

회원용 대시보드 화면:

```text
http://127.0.0.1:5173/dashboard
```

대시보드 오른쪽 하단의 `챗봇` 아이콘을 누르면 채팅창이 열린다.

테스트용 회원 계정:

```text
email: member-dashboard-test@hifive.com
password: test1234
dashboard: SEOUL-TOLL
```

## 현재 연결 흐름

```text
Vue /dashboard 오른쪽 하단 챗봇 위젯
→ /chatbot-api/chat
→ Flask /api/chat
→ PostgreSQL hifive DB
```

Spring Boot 백엔드는 복사본으로 보관되어 있고, 기존 포트 기준은 `8585`입니다.
