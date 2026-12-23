// Con MODO en 1 saca una onda triangular; en 0, una cuadrada.
const int MODO = 4;
const int SALIDA = 25;   // DAC1

int valor = 0;
int paso = 5;
int modoAnterior = -1;

void setup() {
  Serial.begin(115200);
  pinMode(MODO, INPUT);
}

void loop() {
  int modo = digitalRead(MODO);
  if (modo != modoAnterior) {
    Serial.println(modo ? "Onda triangular" : "Onda cuadrada");
    modoAnterior = modo;
  }

  if (modo) {
    valor += paso;
    if (valor >= 255 || valor <= 0) paso = -paso;
    dacWrite(SALIDA, valor);
    delayMicroseconds(20);
  } else {
    dacWrite(SALIDA, 255);
    delayMicroseconds(1000);
    dacWrite(SALIDA, 0);
    delayMicroseconds(1000);
  }
}
