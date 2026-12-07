using System;
using System.Net;
using System.Net.Sockets;
using System.Text;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;

public class LobbyMenu : MonoBehaviour
{
    [SerializeField] private GameObject gameTutorialPanel;
    private SquatHandPointer handPointer;
    private UdpClient listener;
    private IPEndPoint sender = new IPEndPoint(IPAddress.Any, 0);
    private float lastDetectorPacket = float.NegativeInfinity;
    private string detectorState;

    [Serializable]
    private sealed class HandPacket
    {
        public string type;
        public bool active;
        public float x;
        public float y;
        public string state;
        public string name;
        public string message;
        public float progress;
    }

    private void Start()
    {
        Canvas canvas = gameTutorialPanel.GetComponentInParent<Canvas>(true);
        TMP_Text guide = gameTutorialPanel.GetComponentInChildren<TMP_Text>(true);
        foreach (TMP_Text label in gameTutorialPanel.GetComponentsInChildren<TMP_Text>(true))
        {
            if (label.text.Length > guide.text.Length)
                guide = label;
        }
        handPointer = SquatHandPointer.Create(canvas, guide.font);
        handPointer.SetMenuOpen(true);
        handPointer.SetHint("รอกล้อง · เปิด Start-LiveCamera");
        try
        {
            listener = new UdpClient(new IPEndPoint(IPAddress.Loopback, 5005));
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not listen for lobby hand controls: {exception.Message}");
        }
    }

    private void Update()
    {
        if (listener == null)
            return;

        try
        {
            for (int i = 0; i < 32 && listener.Available > 0; i++)
            {
                string json = Encoding.UTF8.GetString(listener.Receive(ref sender));
                try
                {
                    HandPacket packet = JsonUtility.FromJson<HandPacket>(json);
                    if (!string.IsNullOrEmpty(packet?.type))
                        HandleDetectorPacket(packet);
                }
                catch (ArgumentException)
                {
                    // Ignore an invalid detector packet.
                }
            }
        }
        catch (SocketException exception)
        {
            Debug.LogWarning($"Could not receive lobby hand controls: {exception.Message}");
        }

        if (!handPointer.HasRecentPackets)
            handPointer.PauseForMenu();

        if (!handPointer.IsSuspended && Time.unscaledTime - lastDetectorPacket > 4f)
        {
            detectorState = null;
            handPointer.SetHint("รอกล้อง · เปิด Start-LiveCamera");
        }
    }

    private void HandleDetectorPacket(HandPacket packet)
    {
        lastDetectorPacket = Time.unscaledTime;
        handPointer.ReceiveDetectorSignal(packet.type, packet.state, packet.name);
        if (packet.type == "pointer")
        {
            handPointer.Receive(packet.active, packet.x, packet.y);
            return;
        }

        if (packet.type == "calib_status")
        {
            detectorState = "CALIBRATE";
            int percent = Mathf.RoundToInt(Mathf.Clamp01(packet.progress) * 100);
            handPointer.SetHint($"คาลิเบรต {percent}% · {packet.message}");
            return;
        }

        if ((packet.type == "state" || packet.type == "command_ignored") &&
            !string.IsNullOrEmpty(packet.state) && packet.state != detectorState)
        {
            detectorState = packet.state;
            if (detectorState == "PREP" || detectorState == "CALIBRATE")
                handPointer.SetHint("ยืนให้กล้องเห็นทั้งตัว หันเฉียง 30–45° แล้วรอคาลิเบรต");
            else if (detectorState == "LOST")
                handPointer.SetHint("ถอยให้กล้องเห็นทั้งตัว");
        }
    }

    private void OnDisable()
    {
        listener?.Dispose();
        listener = null;
    }

    public void StartGame()
    {
        SceneManager.LoadScene("Battle");
    }

    public void OpenTutorial()
    {
        gameTutorialPanel.SetActive(true);
    }

    public void CloseTutorial()
    {
        gameTutorialPanel.SetActive(false);
    }

    public void OpenSquatPractice()
    {
        SceneManager.LoadScene("SquatPractice");
    }
}
