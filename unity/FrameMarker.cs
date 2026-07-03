using UnityEngine;

/// <summary>
/// Draws a small binary frame-counter marker in the top-left of the Game view
/// so an external screen capture can decode exactly which game frame each
/// captured image shows.
///
/// Layout (left to right, drawn as solid squares):
///   [RED][GREEN][BLUE]  = finder anchor (locates the marker + its scale)
///   [b0][b1]...[b23]    = 24 data squares, white = 1 / black = 0, LSB first,
///                         encoding Time.frameCount
///
/// The analyzer (gameframe.py) finds the RGB anchor, measures the square size
/// from it, and reads the 24 data squares - so exact pixel placement/scale do
/// not need to match, only the BITS count below.
///
/// Usage:
///   1. Put this file anywhere in your Unity project's Assets/.
///   2. Create an empty GameObject (e.g. "FrameMarker") and add this component.
///   3. Enter Play mode and capture. For cleanest decoding run the Game view at
///      1:1 scale (or Maximize On Play) so the squares are not interpolated.
/// </summary>
[DefaultExecutionOrder(32000)]
public class FrameMarker : MonoBehaviour
{
    [Tooltip("Pixels per square in the Game view. Bigger = more robust to scaling.")]
    public int squareSize = 24;

    [Tooltip("Top-left origin of the marker, in Game-view pixels.")]
    public int originX = 0;
    public int originY = 0;

    [Tooltip("Toggle the marker at runtime.")]
    public bool enabledMarker = true;

    // Number of data squares. MUST match BITS in gameframe.py. 24 -> ~16.7M frames.
    public const int Bits = 24;

    static Texture2D _white, _black, _red, _green, _blue;

    void OnGUI()
    {
        if (!enabledMarker || Event.current.type != EventType.Repaint)
            return;

        EnsureTextures();

        // Time.frameCount is unique and monotonic per rendered frame.
        long frame = Time.frameCount;
        int s = squareSize;
        int x = originX;
        int y = originY;

        Color prev = GUI.color;
        GUI.color = Color.white; // DrawTexture tints by GUI.color; keep it neutral

        Blit(ref x, y, s, _red);
        Blit(ref x, y, s, _green);
        Blit(ref x, y, s, _blue);

        for (int i = 0; i < Bits; i++)
            Blit(ref x, y, s, ((frame >> i) & 1L) == 1L ? _white : _black);

        GUI.color = prev;
    }

    static void Blit(ref int x, int y, int s, Texture2D tex)
    {
        GUI.DrawTexture(new Rect(x, y, s, s), tex);
        x += s;
    }

    static void EnsureTextures()
    {
        if (_white != null)
            return;
        _white = Solid(Color.white);
        _black = Solid(Color.black);
        _red = Solid(Color.red);
        _green = Solid(Color.green);
        _blue = Solid(Color.blue);
    }

    static Texture2D Solid(Color c)
    {
        var t = new Texture2D(1, 1, TextureFormat.RGBA32, false);
        t.SetPixel(0, 0, c);
        t.filterMode = FilterMode.Point;
        t.wrapMode = TextureWrapMode.Clamp;
        t.Apply();
        return t;
    }
}
