using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using UnityEngine;

public sealed class SquatUdpReceiver : MonoBehaviour
{
    private const int Port = 5005;
    private const int MaxPacketsPerFrame = 32;
    private const float CalibrationRetrySeconds = 5f;

    [Serializable]
    private sealed class PoseEvent
    {
        public string type;
        public int rep_id;
        public bool correct;
        public bool active;
        public float x;
        public float y;
        public string state;
        public string name;
        public string message;
        public float progress;
        public string clip_status;
        public string clip;
        public string path;
        public string step_status;
    }

    private BattleController battle;
    private UdpClient listener;
    private IPEndPoint sender = new IPEndPoint(IPAddress.Any, 0);
    private IPEndPoint detectorSender;
    private int lastRepId;
    private bool calibrated;
    private bool calibrationStarted;
    private bool waitingForCalibrationResponse;
    private float retryCalibrationAt;

    private void OnEnable()
    {
        battle = GetComponent<BattleController>();
        try
        {
            listener = new UdpClient(new IPEndPoint(IPAddress.Loopback, Port));
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not listen for squat results on UDP {Port}: {exception.Message}");
        }
    }

    private void OnDisable()
    {
        listener?.Dispose();
        listener = null;
    }

    private void Update()
    {
        if (listener == null)
            return;

        if (battle.IsSetComplete)
            battle.MaintainResultMenu();

        if (waitingForCalibrationResponse && !battle.IsSetComplete &&
            Time.unscaledTime >= retryCalibrationAt)
            RequestCalibration();

        try
        {
            for (int i = 0; i < MaxPacketsPerFrame && listener.Available > 0; i++)
            {
                if (!battle.IsWaitingForSquat && !battle.IsSetComplete)
                    return;

                byte[] packet = listener.Receive(ref sender);
                HandlePacket(Encoding.UTF8.GetString(packet));
            }
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not receive squat results: {exception.Message}");
            OnDisable();
        }
    }

    public void BeginCalibration()
    {
        calibrated = false;
        calibrationStarted = false;
        waitingForCalibrationResponse = true;
        battle.SetCameraReady(false, "รอ MediaPipe\nเปิด Start-LiveCamera เพื่อเริ่มคาลิเบรต");
        DiscardPendingResults();
        RequestCalibration();
    }

    private void RequestCalibration()
    {
        retryCalibrationAt = Time.unscaledTime + CalibrationRetrySeconds;
        SquatPracticeReceiver.SendCommand("{\"cmd\":\"all_checks\"}");
        SquatPracticeReceiver.SendCommand("{\"cmd\":\"recalibrate\"}");
    }

    private void DiscardPendingResults()
    {
        try
        {
            // Replace the socket to clear its receive queue before a new set.
            listener?.Dispose();
            listener = new UdpClient(new IPEndPoint(IPAddress.Loopback, Port));
        }
        catch (SocketException exception)
        {
            listener = null;
            Debug.LogWarning($"Could not reopen UDP {Port}: {exception.Message}");
        }
    }

    private void HandlePacket(string json)
    {
        try
        {
            var result = new PoseEvent();
            JsonUtility.FromJsonOverwrite(json, result);
            if (string.IsNullOrEmpty(result.type))
                return;

            battle.ReceiveHandSignal(result.type, result.state, result.name);

            if (!sender.Equals(detectorSender))
            {
                if (result.type == "clip_ready")
                    return;

                detectorSender = new IPEndPoint(sender.Address, sender.Port);
                lastRepId = 0;
                calibrated = false;
                calibrationStarted = false;
                waitingForCalibrationResponse = true;
                battle.SetCameraReady(false, "กำลังเชื่อมต่อ MediaPipe");
            }

            switch (result.type)
            {
                case "pointer":
                    battle.ReceiveHandPointer(result.active, result.x, result.y);
                    break;
                case "rep":
                    if (!string.IsNullOrEmpty(result.step_status) || result.rep_id <= 0 ||
                        result.rep_id <= lastRepId)
                        break;

                    // Deserialize over the opposite value to detect an absent correct field.
                    var requiredFieldCheck = new PoseEvent { correct = !result.correct };
                    JsonUtility.FromJsonOverwrite(json, requiredFieldCheck);
                    if (result.correct == requiredFieldCheck.correct)
                    {
                        lastRepId = result.rep_id;
                        if (battle.IsWaitingForCameraSquat)
                            battle.SubmitSquat(result.correct, result.rep_id,
                                result.clip_status == "pending" ? result.clip : null);
                    }
                    break;
                case "clip_ready":
                    battle.OnSquatClipReady(result.rep_id, result.path);
                    break;
                case "tracking_lost":
                    battle.SetCameraReady(false, "ถอยให้กล้องเห็นทั้งตัว");
                    break;
                case "camera_lost":
                    battle.SetCameraReady(false, "กำลังรอกล้องเชื่อมต่อ");
                    break;
                case "camera_ok":
                    battle.SetCameraReady(false, "กล้องพร้อมแล้ว ยืนให้เห็นทั้งตัว");
                    break;
                case "state":
                    ShowDetectorState(result.state);
                    break;
                case "calib_status":
                    calibrated = false;
                    calibrationStarted = true;
                    waitingForCalibrationResponse = false;
                    int percent = Mathf.RoundToInt(Mathf.Clamp01(result.progress) * 100);
                    battle.SetCameraReady(false, $"คาลิเบรต {percent}%\n{result.message}");
                    break;
                case "calibrated":
                    calibrated = true;
                    waitingForCalibrationResponse = false;
                    battle.SetCameraReady(true, null);
                    break;
                case "rep_rejected":
                    if (battle.IsWaitingForCameraSquat)
                        battle.ShowTrackingStatus(string.IsNullOrWhiteSpace(result.message)
                            ? "ลองสควอทอีกครั้ง"
                            : result.message);
                    break;
            }
        }
        catch (ArgumentException)
        {
            // Malformed packets have no effect on the battle.
        }
    }

    private void ShowDetectorState(string state)
    {
        switch (state)
        {
            case "PREP":
                calibrated = false;
                calibrationStarted = false;
                waitingForCalibrationResponse = false;
                battle.SetCameraReady(false, "เตรียมคาลิเบรต\nยืนให้เห็นทั้งตัวและหันเฉียง 30–45°");
                break;
            case "CALIBRATE":
                calibrated = false;
                calibrationStarted = true;
                waitingForCalibrationResponse = false;
                battle.SetCameraReady(false, "คาลิเบรต 0%\nยืนตรงและอยู่นิ่ง ๆ");
                break;
            case "PAUSED":
                battle.SetCameraReady(false, "พักการตรวจท่า\nกางแขนเป็นตัว T เพื่อเล่นต่อ");
                break;
            case "LOST":
                battle.SetCameraReady(false, "รอให้กล้องเห็นทั้งตัวอีกครั้ง");
                break;
            case "PLAY":
                if (calibrated || calibrationStarted)
                {
                    calibrated = true;
                    battle.SetCameraReady(true, null);
                }
                break;
        }
    }
}
