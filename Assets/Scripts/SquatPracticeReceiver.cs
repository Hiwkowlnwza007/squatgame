using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using UnityEngine;

public sealed class SquatPracticeReceiver : MonoBehaviour
{
    [Serializable]
    public sealed class Annotation
    {
        public string detail;
        public string what_wrong;
        public string how_to_fix;

        internal static string GetCorrection(Annotation[] annotations, string fallback)
        {
            if (annotations == null)
                return fallback;

            foreach (Annotation correction in annotations)
            {
                if (correction == null)
                    continue;

                if (!string.IsNullOrWhiteSpace(correction.detail))
                    return correction.detail;

                if (!string.IsNullOrWhiteSpace(correction.what_wrong))
                    return string.IsNullOrWhiteSpace(correction.how_to_fix)
                        ? correction.what_wrong
                        : $"{correction.what_wrong}\n{correction.how_to_fix}";

                if (!string.IsNullOrWhiteSpace(correction.how_to_fix))
                    return correction.how_to_fix;
            }

            return fallback;
        }
    }

    [Serializable]
    private sealed class PoseEvent
    {
        public string type;
        public string state;
        public string name;
        public string message;
        public int rep_id;
        public bool correct;
        public bool active;
        public float x;
        public float y;
        public float progress;
        public string step_status;
        public Annotation[] annotations;
    }

    [SerializeField] private SquatPracticeUI practiceUI;
    private static readonly IPEndPoint CommandAddress = new IPEndPoint(IPAddress.Loopback, 5006);
    private UdpClient listener;
    private IPEndPoint sender = new IPEndPoint(IPAddress.Any, 0);
    private IPEndPoint detector;
    private int lastRepId;

    private void OnEnable()
    {
        try
        {
            listener = new UdpClient(new IPEndPoint(IPAddress.Loopback, 5005));
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not listen for squat practice: {exception.Message}");
        }
    }

    private void OnDisable()
    {
        if (listener == null)
            return;

        SendCommand("{\"cmd\":\"all_checks\"}");
        listener.Dispose();
        listener = null;
    }

    public static void SendCommand(string json)
    {
        try
        {
            using (var client = new UdpClient())
            {
                byte[] packet = Encoding.UTF8.GetBytes(json);
                client.Send(packet, packet.Length, CommandAddress);
            }
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not send MediaPipe command: {exception.Message}");
        }
    }

    private void Update()
    {
        if (listener == null)
            return;

        try
        {
            for (int i = 0; i < 32 && listener.Available > 0; i++)
                HandlePacket(Encoding.UTF8.GetString(listener.Receive(ref sender)));
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not receive squat practice results: {exception.Message}");
        }
    }

    private void HandlePacket(string json)
    {
        try
        {
            PoseEvent packet = JsonUtility.FromJson<PoseEvent>(json);
            if (packet == null || string.IsNullOrEmpty(packet.type))
                return;

            practiceUI.ReceiveHandSignal(packet.type, packet.state, packet.name);

            if (!sender.Equals(detector))
            {
                detector = new IPEndPoint(sender.Address, sender.Port);
                lastRepId = 0;
                practiceUI.DetectorChanged();
            }

            switch (packet.type)
            {
                case "pointer":
                    practiceUI.ReceiveHandPointer(packet.active, packet.x, packet.y);
                    break;
                case "rep_start":
                    practiceUI.StartSquat();
                    break;
                case "rep":
                    if (packet.rep_id <= lastRepId || !string.IsNullOrEmpty(packet.step_status))
                        break;

                    var requiredField = new PoseEvent { correct = !packet.correct };
                    JsonUtility.FromJsonOverwrite(json, requiredField);
                    if (requiredField.correct != packet.correct)
                        break;

                    lastRepId = packet.rep_id;
                    practiceUI.ShowResult(packet.correct, packet.annotations);
                    break;
                case "state":
                    practiceUI.ShowDetectorState(packet.state);
                    break;
                case "tracking_lost":
                    practiceUI.ShowTrackingUnavailable("ถอยจนเห็นทั้งตัวในกล้อง");
                    break;
                case "camera_lost":
                    practiceUI.ShowTrackingUnavailable("รอเชื่อมต่อกล้อง");
                    break;
                case "calib_status":
                    practiceUI.ShowCalibration(packet.progress, packet.message);
                    break;
                case "calibrated":
                    practiceUI.CalibrationComplete();
                    break;
                case "rep_rejected":
                    practiceUI.RejectSquat(packet.message);
                    break;
                case "summary":
                    practiceUI.DetectorChanged();
                    break;
            }
        }
        catch (ArgumentException)
        {
            // Ignore packets that do not match the detector protocol.
        }
    }
}
