# 샘플 런 R00-0006-drift

SIL_HACKATHON `inter_final`의 `result/result_10`에 있던 **실제 CARLA** 런이다. Town10HD_Opt, 시드 17, MPC drift, t=38.02s부터, t=41.05s에 LQR로 인계. 전방 프레임과 클립은 그 런의 카메라다.

이 폴더에는 `run_137.log` 레코더 파일이 없다. 그 실행은 `start_recorder`를 쓰지 않았다. 주변 차량 궤적과 월드 좌표 경로도 그때 로그에 없다. `run_capture.py`가 만드는 폴더는 그 칸을 채운다.

프로세스는 예외 없이 끝났고 경로 점수는 40.64였다. 충돌 목록은 비어 있다. 문제는 인계다.
